"""Test de bout en bout contre un faux serveur Emby (httpx.MockTransport)."""
import base64
import copy
import json
import re
import time
import io
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import catalog, config, db, deps, main, manual, posters, tpdb  # noqa: E402
from app.routes import lot as r_lot  # noqa: E402
from app.emby import Emby  # noqa: E402



def _core(ring: list[dict]) -> list[dict]:
    """Tranches d'un anneau sans le nombre de titres ni la taille (vérifiés à part)."""
    return [{k: x[k] for k in ("key", "value", "pct")} for x in ring]

def _jpeg():
    b = io.BytesIO()
    Image.new("RGB", (200, 300), (10, 120, 200)).save(b, "JPEG")
    return b.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    films = tmp_path / "films" / "Dune (2021)"
    series = tmp_path / "series" / "Severance"
    (series / "Season 1").mkdir(parents=True)
    films.mkdir(parents=True)
    (films / "Dune (2021).mkv").write_bytes(b"v")

    items = {
        "L1": [{"Id": "10", "Type": "Movie", "Name": "Dune", "ProductionYear": 2021, "Path": str(films / "Dune (2021).mkv"),
                "ProviderIds": {"Tmdb": "438631"}, "ImageTags": {"Primary": "t"}}],
        "L2": [
            {"Id": "20", "Type": "Series", "Name": "Severance", "ProductionYear": 2022, "Path": str(series)},
            {"Id": "21", "Type": "Season", "Name": "Season 1", "IndexNumber": 1, "SeriesId": "20", "ParentId": "20",
             "SeriesName": "Severance", "Path": str(series / "Season 1")},
        ],
    }
    libs = [{"Name": "Films", "CollectionType": "movies", "ItemId": "L1"},
            {"Name": "Séries", "CollectionType": "tvshows", "ItemId": "L2"}]
    # items et libs : un test peut ajouter des titres ou des médiathèques avant de scanner
    calls = {"posts": [], "refresh": [], "items": items, "libs": libs}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/emby/Library/VirtualFolders":
            return httpx.Response(200, json=libs)
        if path == "/emby/Items":
            rows = items[req.url.params.get("ParentId") or req.url.params["IncludeItemTypes"]]
            return httpx.Response(200, json={"Items": rows, "TotalRecordCount": len(rows)})
        if path.startswith("/emby/Items/") and path.endswith("/Images/Primary"):
            if req.method == "POST":
                calls["posts"].append((path, req.headers.get("content-type"), req.content))
                return httpx.Response(204)
            return httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"})
        if path.endswith("/Refresh"):
            calls["refresh"].append(path)
            return httpx.Response(204)
        if path == "/emby/Users":
            return httpx.Response(200, json=[{"Id": "u1", "Policy": {"IsAdministrator": True}}])
        if path.startswith("/emby/Users/u1/Items/"):  # fiche complète (éditeur de métadonnées)
            iid = path.rsplit("/", 1)[1]
            row = next(r for v in items.values() for r in v if r["Id"] == iid)
            return httpx.Response(200, json={**row, **calls.setdefault("saved", {}).get(iid, {})})
        if req.method == "POST" and path.startswith("/emby/Items/") and path.count("/") == 3:  # fiche enregistrée
            iid, dto = path.rsplit("/", 1)[1], json.loads(req.content)
            calls.setdefault("saved", {})[iid] = dto
            for v in items.values():
                for r in v:
                    if r["Id"] == iid:
                        r["Genres"] = dto["Genres"]
            return httpx.Response(204)
        if path.startswith("/emby/Collections/") and path.endswith("/Items"):  # ajout ou retrait dans une collection
            cid, ids = path.split("/")[3], req.url.params["Ids"].split(",")
            calls.setdefault("coll", []).append((req.method, cid, ids))
            rows = items.setdefault(cid, [])
            every = {r["Id"]: r for k, v in items.items() if k != cid for r in v}
            if req.method == "POST":
                rows.extend(every[i] for i in ids if i in every and all(r["Id"] != i for r in rows))
            else:
                rows[:] = [r for r in rows if r["Id"] not in ids]
            return httpx.Response(204)
        return httpx.Response(404)

    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Emby("http://emby:8096", "key", transport=httpx.MockTransport(handler)))
    imp = tmp_path / "import"
    imp.mkdir()
    with TestClient(main.app) as client:
        client.put("/api/settings", json={"dry_run": False, "write_mode": "both", "import_dir": str(imp), "emby_url": "http://emby:8096", "emby_key": "key"})
        yield client, tmp_path, imp, calls


def test_full_flow(env):
    client, tmp, imp, calls = env
    assert client.get("/api/items?status=all").json()["last_scan"] is None
    assert client.post("/api/scan").json()["total"] == 3
    items = client.get("/api/items?status=all").json()
    assert items["total"] == 2  # le film et la série : les saisons ne sont pas dans la grille
    assert client.get("/api/items?status=all&type=Season").json()["total"] == 1
    assert items["last_scan"] > 0  # « Dernier scan il y a … » à côté du bouton Scanner

    d = client.get("/api/items/10").json()
    assert d["target"]["file"] == "poster.jpg" and d["target"]["dir_exists"]
    assert "emby_key" not in client.get("/api/settings").json()
    assert client.get("/api/settings").json()["emby_key_set"] is True

    poster = _jpeg()
    (imp / "Dune (2021).jpg").write_bytes(poster)
    client.post("/api/import/rescan")
    assert [i["id"] for i in client.get("/api/items?status=redhead").json()["items"]] == ["10"]

    body = {"item_id": "10", "source": {"kind": "import", "ref": "Dune (2021).jpg"}, "style": None}
    target = tmp / "films" / "Dune (2021)" / "poster.jpg"

    sim = client.post("/api/apply", json={**body, "dry_run": True}).json()
    assert sim["dry_run"] and sim["plan"]["file"] == str(target) and not target.exists()

    done = client.post("/api/apply", json={**body, "dry_run": False}).json()
    assert target.read_bytes() == poster
    path, ctype, content = calls["posts"][0]
    assert path == "/emby/Items/10/Images/Primary" and ctype == "image/jpeg"
    assert base64.b64decode(content) == poster  # corps encodé en base64
    assert calls["refresh"] == ["/emby/Items/10/Refresh"]
    assert client.get("/api/items?status=done").json()["total"] == 1
    h = client.get("/api/history").json()[0]
    assert (h["type"], h["detail"]["retouches"]) == ("Movie", []) and h["library"]  # posée telle quelle

    client.post(f"/api/history/{done['history_id']}/restore")
    assert not target.exists()
    assert client.get("/api/history").json()[0]["restored"] == 1


def test_resume_du_titre(env):
    """Retour du 2 janvier 2027 : la fiche d'un titre de la Médiathèque montre son résumé, demandé au serveur."""
    client, _tmp, _imp, calls = env
    client.post("/api/scan")
    calls["items"]["L1"][0]["Overview"] = "  Paul Atréides rejoint les Fremen.  "
    assert client.get("/api/items/10/overview").json() == {"overview": "Paul Atréides rejoint les Fremen."}
    assert client.get("/api/items/20/overview").json() == {"overview": ""}
    assert client.get("/api/items/999/overview").status_code == 404


def test_season_target_and_render_apply(env):
    client, tmp, imp, calls = env
    client.post("/api/scan")
    t = client.get("/api/items/21").json()["target"]
    assert t["file"] == "season01-poster.jpg" and t["dir"].endswith("Severance")

    (imp / "Severance (2022) - Season 1.jpg").write_bytes(_jpeg())
    client.post("/api/import/rescan")
    style = {"frame": {"enabled": True, "thickness": 20, "color": "#ff0000"}, "texts": [{"text": "Hello", "size": 90}]}
    r = client.post("/api/apply", json={"item_id": "21", "mode": "file", "dry_run": False, "style": style,
                                        "source": {"kind": "import", "ref": "Severance (2022) - Season 1.jpg"}})
    assert r.status_code == 200
    out = Image.open(tmp / "series" / "Severance" / "season01-poster.jpg")
    assert out.size == (1000, 1500)


def test_import_path_traversal_blocked(env):
    client, *_ = env
    assert client.get("/api/import/image?rel=../../etc/passwd").status_code == 400


def test_tpdb_disabled_by_default(env):
    client, *_ = env
    assert client.get("/api/items/10/tpdb").json() == {"enabled": False, "results": []}
    assert client.get("/api/tpdb/image/1").status_code == 400


SEARCH_PAGE = """
<a class="btn btn-dark-lighter flex-grow-1" href="https://theposterdb.com/posters/42709"><strong>Dune</strong> (1984)</a>
<a class="btn btn-dark-lighter flex-grow-1" href="https://theposterdb.com/posters/42710"><strong>Dune</strong> (2021)</a>"""
TITLE_PAGE = """
<picture><source type="image/jpeg" srcset="https://images.theposterdb.com/p/optimized/movies/42710/a.jpg"></picture>
<div class="overlay" data-poster-id='554' data-poster-type='movie'><p class="text-break">Dune (2021)</p>
<p>by <a href="https://theposterdb.com/user/deArt">deArt</a></p></div>
<picture><source type="image/jpeg" srcset="https://images.theposterdb.com/p/optimized/movies/42710/b.jpg"></picture>
<div class="overlay" data-poster-id='555' data-poster-type='movie'><p class="text-break">Dune (2021)</p>
<p>by <a href="https://theposterdb.com/user/RedHeadJedi">RedHeadJedi</a></p></div>"""


def test_tpdb_on_demand_search_cache_and_pause(env, monkeypatch):
    client, tmp, imp, calls = env
    client.post("/api/scan")
    seen, home = [], []  # home : la page d'accueil répond (test de connexion), sinon 429

    def handler(req):
        seen.append(str(req.url))
        if req.url.path == "/" and home:
            return httpx.Response(200, text="<html></html>")
        if req.url.path == "/search":
            return httpx.Response(200, text=SEARCH_PAGE)
        if req.url.path == "/posters/42710":
            return httpx.Response(200, text=TITLE_PAGE)
        if req.url.path == "/api/assets/555":
            return httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"})
        return httpx.Response(429)

    monkeypatch.setattr(tpdb, "_client", lambda cfg, transport=None: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    monkeypatch.setattr(tpdb.LIMITER, "wait", lambda delay: None)
    tpdb.PAUSE["until"] = 0
    assert client.get("/api/settings").json()["tpdb_user"] == ""  # aucun artiste préféré par défaut
    client.put("/api/settings", json={"tpdb_enabled": True, "tpdb_user": "RedHeadJedi"})

    r = client.get("/api/items/10/tpdb").json()
    # Dune (1984) écarté (mauvaise année) ; l'affiche du profil réglé passe en tête ; identifiants d'affiche
    assert [(x["id"], x["user"], x["mine"]) for x in r["results"]] == [(555, "RedHeadJedi", True), (554, "deArt", False)]
    assert r["results"][0]["thumb"].startswith("https://images.theposterdb.com/")
    assert r["title"] == {"name": "Dune", "year": 2021, "url": "https://theposterdb.com/posters/42710"}
    # deux requêtes : la recherche (section films) puis la page du titre
    assert not r["cached"] and len(seen) == 2
    assert "/search?term=Dune&section=movies" in seen[0] and seen[1].endswith("/posters/42710")
    assert client.get("/api/items/10/tpdb").json()["cached"] and len(seen) == 2  # pas de nouvelle requête
    client.put("/api/settings", json={"tpdb_user": ""})  # sans artiste préféré : l'ordre du site, aucune en tête
    r = client.get("/api/items/10/tpdb").json()
    assert [(x["id"], x["mine"]) for x in r["results"]] == [(554, False), (555, False)] and r["user"] == "" and len(seen) == 2
    client.put("/api/settings", json={"tpdb_user": "RedHeadJedi"})
    assert client.get("/api/tpdb/image/555?w=100").headers["content-type"] == "image/jpeg"

    r = client.get("/api/tpdb/image/999")  # 429 -> pause d'une heure
    assert r.status_code == 400
    n = len(seen)
    assert "pause" in client.get("/api/items/10/tpdb?refresh=true").json()["error"] and len(seen) == n
    tpdb.PAUSE["until"] = 0

    # « Tester » (Connexions) : sur clic seulement, une requête (la page d'accueil) ; jamais par « Tout tester »
    n = len(seen)
    client.post("/api/settings/test")
    assert len(seen) == n
    r = client.post("/api/settings/test?part=tpdb").json()["tpdb"]
    assert not r["ok"] and "pause" in r["detail"] and len(seen) == n + 1 and seen[-1] == "https://theposterdb.com/"  # 429
    r = client.post("/api/settings/test?part=tpdb").json()["tpdb"]
    assert not r["ok"] and len(seen) == n + 1  # en pause : aucune requête
    tpdb.PAUSE["until"] = 0
    home.append(1)
    assert client.post("/api/settings/test?part=tpdb").json()["tpdb"] == {"ok": True, "detail": "site joignable, sans cookie"}
    assert client.get("/api/connections").json()["tpdb"]["last"]["ok"]
    client.put("/api/settings", json={"tpdb_enabled": False})
    n = len(seen)
    assert client.post("/api/settings/test?part=tpdb").json()["tpdb"] == {"ok": False, "detail": "source coupée"} and len(seen) == n


def test_tpdb_more_fetches_next_page_on_click_only(env, monkeypatch):
    client, *_ = env
    client.post("/api/scan")
    seen = []
    nxt = '<ul class="pagination"><li><a class="page-link" href="https://theposterdb.com/posters/42710?page=2" rel="next">Next</a></li></ul>'
    page2 = TITLE_PAGE.replace("555", "557").replace("554", "556")

    def handler(req):
        seen.append(str(req.url))
        if req.url.path == "/search":
            return httpx.Response(200, text=SEARCH_PAGE)
        if req.url.params.get("page") == "2":
            return httpx.Response(200, text=page2)
        return httpx.Response(200, text=TITLE_PAGE + nxt)

    monkeypatch.setattr(tpdb, "_client", lambda cfg, transport=None: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(tpdb.LIMITER, "wait", lambda delay: None)
    tpdb.PAUSE["until"] = 0
    client.put("/api/settings", json={"tpdb_enabled": True})
    r = client.get("/api/items/10/tpdb?refresh=true").json()  # page 1 : recherche + page du titre
    assert r["more"] is True and r["page"] == 1 and len(seen) == 2
    r = client.get("/api/items/10/tpdb?page=2").json()  # « Voir plus » : une seule requête, la page 2
    assert len(seen) == 3 and seen[2].endswith("/posters/42710?page=2")
    assert [x["id"] for x in r["results"]] == [557, 556] and r["more"] is False and r["page"] == 2
    assert client.get("/api/items/10/tpdb?page=2").json()["cached"] and len(seen) == 3  # gardée 30 jours


def test_tpdb_season_uses_season_filter(env, monkeypatch):
    client, *_ = env
    client.post("/api/scan")
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if req.url.path == "/search":
            return httpx.Response(200, text='<a class="btn btn-dark-lighter" href="/posters/77"><strong>Severance</strong> (2022)</a>')
        return httpx.Response(200, text="")

    monkeypatch.setattr(tpdb, "_client", lambda cfg, transport=None: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(tpdb.LIMITER, "wait", lambda delay: None)
    tpdb.PAUSE["until"] = 0
    client.put("/api/settings", json={"tpdb_enabled": True})
    r = client.get("/api/items/21/tpdb").json()
    assert "section=shows" in seen[0] and seen[1].endswith("/posters/77?season=1")
    assert r["results"] == [] and r["title"]["url"].endswith("/posters/77?season=1")


def test_items_counts_for_sidebar(env):
    client, *_ = env
    client.post("/api/scan")
    client.post("/api/items/20/decision", json={"status": "ignored"})
    try:
        d = client.get("/api/items?status=todo").json()
        c = d["counts"]
        # par statut, avec les autres filtres (aucun ici) ; « à traiter » compte aussi les affiches importées
        assert c["all"] == 2 and c["ignored"] >= 1 and c["todo"] + c["done"] + c["ignored"] == 2
        assert c["redhead"] <= c["todo"] and d["total"] == c["todo"]
        # par bibliothèque, avec le statut choisi : Severance (ignorée) ne compte pas dans « à traiter »
        assert sum(d["lib_counts"].values()) == c["todo"] and d["lib_counts"].get("Séries", 0) <= 1
        # plusieurs états (l'un ou l'autre), ou Exclure (aucun d'eux) ; « all » et l'absence de statut : tous
        ids = lambda qs: sorted(i["id"] for i in client.get("/api/items?" + qs).json()["items"])
        assert ids("status=todo&status=ignored") == ids("status=all") == ids("") == ["10", "20"]
        assert ids("status=todo,ignored") == ["10", "20"] and ids("status=ignored&xstatus=true") == ["10"]
        assert ids("status=ignored") == ["20"] and ids("status=nope") == ["10", "20"]
        # plusieurs médiathèques : l'une ou l'autre
        assert ids("library=Films&library=Séries") == ["10", "20"] and ids("library=Films") == ["10"]
        d = client.get("/api/items?status=all&library=Films").json()
        assert d["counts"]["all"] == 1 and d["lib_counts"] == {"Films": 1, "Séries": 1} and d["lib_seasons"] == {"Séries": 1}
        # avec un type : les compteurs du statut le suivent, ceux des médiathèques non (toutes restent au panneau)
        d = client.get("/api/items?status=all&type=Series").json()
        assert d["counts"]["all"] == 1 and d["lib_counts"] == {"Films": 1, "Séries": 1}
        s = d["items"][0]
        assert s["id"] == "20" and s["seasons"] == 1 and s["seasons_todo"] == 0  # sa saison n'est pas à traiter
    finally:
        client.post("/api/items/20/decision", json={"status": "todo"})


def test_item_neighbors_follow_filters_and_keep_current(env):
    client, *_ = env
    client.post("/api/scan")
    # ordre de la grille : Dune (film), puis Severance (sa saison n'est pas dans la grille)
    d = client.get("/api/items/20/neighbors?status=all").json()
    assert (d["prev"]["id"], d["next"], d["position"], d["total"]) == ("10", None, 2, 2)
    assert d["prev"]["display"] == "Dune"
    first = client.get("/api/items/10/neighbors?status=all").json()
    assert first["prev"] is None and first["next"]["id"] == "20"
    # filtre de type : seule la saison reste ; le titre ouvert (une série) garde sa place
    d = client.get("/api/items/20/neighbors?status=all&type=Season").json()
    assert d["prev"] is None and d["next"]["id"] == "21" and d["total"] == 2
    client.post("/api/items/21/decision", json={"status": "ignored"})
    try:  # un titre ignoré sort de « Ignorés » exclu… sauf s'il est celui qu'on regarde
        d = client.get("/api/items/21/neighbors?status=ignored").json()
        assert d["prev"] is None and d["next"] is None and d["total"] >= 1
    finally:
        client.post("/api/items/21/decision", json={"status": "todo"})
    assert client.get("/api/items/nope/neighbors").status_code == 404


def test_exclude_dirs_from_settings_and_env(env, monkeypatch):
    client, tmp, *_ = env
    client.post("/api/scan")
    ids = lambda: [i["id"] for t in ("", "Season") for i in client.get("/api/items?status=all&type=" + t).json()["items"]]
    assert ids() == ["10", "20", "21"]  # rien n'est exclu par défaut
    try:
        # un nom de dossier, à n'importe quel niveau, sans tenir compte des majuscules
        r = client.put("/api/settings", json={"exclude_dirs": "season 1\n\n  season 1  "}).json()
        assert r["exclude_dirs"] == ["season 1"]
        assert ids() == ["10", "20"]
        assert client.get("/api/items/20/neighbors?status=all").json()["next"] is None
        assert client.get("/api/items/21").status_code == 404
        # un chemin : le dossier et tout ce qu'il contient (la série et ses saisons)
        client.put("/api/settings", json={"exclude_dirs": [str(tmp / "series")]})
        assert ids() == ["10"]
        # la variable du compose s'ajoute toujours aux réglages et se voit dans l'interface
        monkeypatch.setenv("EXCLUDE_DIRS", "Dune (2021); autre")
        assert ids() == []
        assert client.get("/api/settings").json()["exclude_dirs_env"] == ["Dune (2021)", "autre"]
    finally:
        client.put("/api/settings", json={"exclude_dirs": []})


def test_filters_missing_new_and_sorts(env):
    import time

    from app import db
    client, *_ = env
    client.post("/api/scan")
    ids = lambda qs: [i["id"] for i in client.get("/api/items?status=all&" + qs).json()["items"]]
    # sans affiche dans Emby : Severance (et sa saison, hors de la grille ; Dune a une image principale)
    assert ids("missing=true") == ["20"] and ids("missing=true&type=Season") == ["21"]
    assert client.get("/api/items?status=all").json()["counts"]["missing"] == 1
    # tris : année récente (la saison prend l'année de sa série), année ancienne, ajout récent
    assert ids("sort=year") == ["20", "10"]
    assert ids("sort=year_asc") == ["10", "20"]
    with db.conn() as c:
        c.execute("UPDATE items SET added = CASE id WHEN '10' THEN '2026-12-01T10:00:00Z' WHEN '21' THEN '2026-11-01T10:00:00Z' ELSE '2020-01-01T00:00:00Z' END")
    assert ids("sort=added") == ["10", "20"]
    # une saison ouverte depuis sa série garde sa place dans l'ordre de la grille
    assert client.get("/api/items/21/neighbors?status=all&sort=added").json()["prev"]["id"] == "10"
    assert client.get("/api/items/10/neighbors?status=all&sort=added").json()["next"]["id"] == "20"
    # nouveaux : apparus depuis moins de 7 jours ; un titre déjà connu garde sa date au scan suivant
    with db.conn() as c:
        c.execute("UPDATE items SET first_seen = 0")
        c.execute("UPDATE items SET first_seen = ? WHERE id = '20'", (time.time() - 3600,))
    assert ids("new=true") == ["20"]
    d = client.get("/api/items?status=all").json()
    assert d["counts"]["new"] == 1 and [i["new"] for i in d["items"]] == [False, True]
    client.post("/api/scan")
    assert ids("new=true") == ["20"]
    rows = [dict(r) for r in db.all_items()] + [{**dict(db.get_item("10")), "id": "99", "first_seen": None}]
    db.replace_items(rows)  # un titre inconnu jusqu'ici : « nouveau » (ce n'est pas le premier scan)
    assert db.get_item("99")["first_seen"] > time.time() - 60 and db.get_item("10")["first_seen"] == 0
    client.post("/api/scan")
    assert db.get_item("99") is None


def test_auto_scan_runs_when_due_and_keeps_error(env, monkeypatch):
    import time

    from app import db
    client, *_ = env
    try:
        assert client.put("/api/settings", json={"scan_every": 5}).json()["scan_every"] == 0  # valeur hors liste
        catalog.AUTO.stop.set()  # la boucle de fond ne doit pas interférer avec le test
        client.put("/api/settings", json={"scan_every": 6})
        db.meta_set("last_scan", time.time() - 7 * 3600)
        db.meta_set("auto_scan_try", None)
        assert catalog.AUTO.run_once() is True  # dû : scan lancé
        s = client.get("/api/settings").json()["scan"]
        assert s["last"] > time.time() - 60 and s["auto_error"] is None and s["next"] > time.time() + 5 * 3600
        assert catalog.AUTO.run_once() is False  # pas encore dû
        db.meta_set("last_scan", time.time() - 7 * 3600)

        def down(cfg=None):
            raise ValueError("Emby injoignable")
        monkeypatch.setattr(deps, "make_emby", down)
        assert catalog.AUTO.run_once() is False
        assert client.get("/api/settings").json()["scan"]["auto_error"]["message"] == "Emby injoignable"
        assert catalog.AUTO.run_once() is False  # pas de nouvel essai avant la prochaine échéance
    finally:
        client.put("/api/settings", json={"scan_every": 0})
        db.meta_set("auto_scan_error", None)


def test_unignore(env):
    client, *_ = env
    client.post("/api/scan")
    client.post("/api/items/10/decision", json={"status": "ignored"})
    assert client.get("/api/items/10").json()["status"] == "ignored"
    assert [i["id"] for i in client.get("/api/items?status=ignored").json()["items"]] == ["10"]
    client.post("/api/items/10/decision", json={"status": "todo"})
    assert client.get("/api/items/10").json()["status"] != "ignored"
    assert client.get("/api/items?status=ignored").json()["total"] == 0


def test_restore_original_undoes_every_write(env):
    client, tmp, imp, calls = env
    client.post("/api/scan")
    folder = tmp / "films" / "Dune (2021)"
    original = _jpeg()
    (folder / "folder.jpg").write_bytes(original)  # affiche d'avant Postero
    (imp / "Dune (2021).jpg").write_bytes(_jpeg())
    client.post("/api/import/rescan")
    body = {"item_id": "10", "source": {"kind": "import", "ref": "Dune (2021).jpg"}, "style": None, "dry_run": False}
    client.post("/api/apply", json=body)
    client.post("/api/apply", json={**body, "style": {"frame": {"enabled": True, "thickness": 10, "color": "#ff0000"}}})
    assert client.get("/api/items/10").json()["applied_count"] == 2
    assert not (folder / "folder.jpg").exists() and (folder / "poster.jpg").exists()

    n_posts = len(calls["posts"])
    r = client.post("/api/items/10/restore-original").json()
    assert r == {"ok": True, "restored": 2}
    assert (folder / "folder.jpg").read_bytes() == original and not (folder / "poster.jpg").exists()
    assert len(calls["posts"]) == n_posts + 2  # images Emby d'avant renvoyées, la plus ancienne en dernier
    d = client.get("/api/items/10").json()
    assert d["applied_count"] == 0 and d["status"] != "done"
    assert all(h["restored"] for h in client.get("/api/history").json() if h["item_id"] == "10")
    assert client.post("/api/items/10/restore-original").status_code == 400


def test_manifest_and_icons_for_home_screen(env):
    client, *_ = env
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
    m = r.json()
    assert m["display"] == "standalone" and m["start_url"] == "/"
    for icon in m["icons"]:
        img = client.get(icon["src"])
        assert img.status_code == 200
        w, h = Image.open(io.BytesIO(img.content)).size
        assert f"{w}x{h}" == icon["sizes"]
    assert client.get("/static/icons/apple-touch-icon.png").status_code == 200
    page = client.get("/").text
    assert 'rel="manifest"' in page and 'rel="apple-touch-icon"' in page


def test_history_thumbs_before_and_after(env):
    client, tmp, imp, calls = env
    client.post("/api/scan")
    b = io.BytesIO()
    Image.new("RGB", (400, 600), (220, 30, 30)).save(b, "JPEG")
    (imp / "Dune (2021).jpg").write_bytes(b.getvalue())
    client.post("/api/import/rescan")
    body = {"item_id": "10", "source": {"kind": "import", "ref": "Dune (2021).jpg"}, "style": None, "dry_run": False}

    def color(hid, which):
        r = client.get(f"/api/history/{hid}/thumb/{which}")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        im = Image.open(io.BytesIO(r.content))
        assert max(im.size) <= 300
        return im.getpixel((im.width // 2, im.height // 2))

    # Fichier seul : l'image d'avant est lue chez Emby (bleue), avant l'écriture ; l'image d'après est la rouge.
    hid = client.post("/api/apply", json={**body, "mode": "file"}).json()["history_id"]
    assert color(hid, "before")[2] > 150 and color(hid, "after")[0] > 150
    assert client.get("/api/history").json()[0]["thumbs"] == {"before": True, "after": True}

    # Entrée sans miniature enregistrée (journal d'avant) : repli sur la sauvegarde de l'image Emby.
    hid = client.post("/api/apply", json={**body, "mode": "api"}).json()["history_id"]
    saved = lambda: sorted(p.name for p in (config.DATA_DIR / "thumbs").glob(f"{hid}-*"))  # noqa: E731
    for name in saved():
        (config.DATA_DIR / "thumbs" / name).unlink()
    assert color(hid, "before")[2] > 150
    assert [n.rsplit("-", 1)[1] for n in saved()] == ["before.jpg"]  # gardée pour la fois suivante
    assert color(hid, "after")[2] > 150  # mode API, toujours en place : l'image d'après est lue chez Emby
    assert client.get("/api/history/999/thumb/before").status_code == 404


def test_backups_prune_keeps_what_restores_the_original(env):
    client, tmp, imp, calls = env
    client.post("/api/scan")
    target = tmp / "films" / "Dune (2021)" / "poster.jpg"

    def jpeg(rgb):
        b = io.BytesIO()
        Image.new("RGB", (40, 60), rgb).save(b, "JPEG")
        return b.getvalue()

    with db.conn() as c:  # la base est partagée entre les tests : journal vide pour ce titre
        c.execute("DELETE FROM history")
    original = jpeg((0, 200, 0))
    target.write_bytes(original)  # l'affiche d'avant Postero, à côté du film
    hids = []
    for n, rgb in enumerate([(200, 0, 0), (0, 0, 200), (200, 200, 0)]):
        (imp / f"v{n}.jpg").write_bytes(jpeg(rgb))
        client.post("/api/import/rescan")
        hids.append(client.post("/api/apply", json={"item_id": "10", "mode": "both", "dry_run": False, "style": None,
                                                   "source": {"kind": "import", "ref": f"v{n}.jpg"}}).json()["history_id"])
    with db.conn() as c:  # les trois écritures datent de 100 jours
        c.executemany("UPDATE history SET ts=ts-? WHERE id=?", [(100 * 86400, h) for h in hids])

    assert client.get("/api/backups?older_than_days=200").json()["prunable"]["entries"] == 0
    stats = client.get("/api/backups?older_than_days=90").json()
    assert stats["prunable"]["entries"] == 2 and stats["prunable"]["files"] == 4  # la première entrée est gardée
    assert client.post("/api/backups/prune", json={"older_than_days": 10}).status_code == 400
    for p in (config.DATA_DIR / "thumbs").glob(f"{hids[1]}-*"):
        p.unlink()  # entrée d'avant les miniatures
    assert client.post("/api/backups/prune", json={"older_than_days": 90}).json()["files"] == 4
    assert client.get(f"/api/history/{hids[1]}/thumb/before").status_code == 200  # tirée avant la suppression
    assert client.get("/api/backups?older_than_days=90").json()["prunable"]["entries"] == 0

    r = client.post(f"/api/history/{hids[2]}/restore")
    assert r.status_code == 400 and "nettoyage" in r.json()["detail"]
    assert client.post("/api/items/10/restore-original").json()["restored"] == 3
    assert target.read_bytes() == original  # l'affiche d'avant Postero est revenue
    assert base64.b64decode(calls["posts"][-1][2]) == _jpeg()  # et l'image Emby d'origine renvoyée


def test_ui_files_are_revalidated():
    """CSS, JS et pages : revérifiés à chaque chargement, pour qu'une mise à jour s'affiche sans vider le cache."""
    client = TestClient(main.app)
    r = client.get("/static/style.css")
    assert r.headers["cache-control"] == "no-cache" and r.headers.get("etag")
    assert client.get("/static/style.css", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert "no-cache" not in client.get("/static/icons/icon-192.png").headers.get("cache-control", "")


def test_tmdb_posters_follow_language_order():
    """Affiches TMDB rangées par langue dans l'ordre du réglage (sans texte d'abord par défaut), puis par note."""
    import httpx as _httpx
    from app import config as _config
    from app.tmdb import Tmdb

    seen = {}

    def handler(req):
        seen["langs"] = req.url.params.get("include_image_language")
        return _httpx.Response(200, json={"posters": [
            {"file_path": "/en1.jpg", "iso_639_1": "en", "vote_average": 9, "width": 1000},
            {"file_path": "/fr1.jpg", "iso_639_1": "fr", "vote_average": 5, "width": 1000},
            {"file_path": "/nt1.jpg", "iso_639_1": None, "vote_average": 3, "width": 1000},
            {"file_path": "/nt2.jpg", "iso_639_1": None, "vote_average": 7, "width": 1000},
            {"file_path": "/fr2.jpg", "iso_639_1": "fr", "vote_average": 8, "width": 1000},
        ]})

    tm = Tmdb("k", transport=_httpx.MockTransport(handler))
    order = lambda langs: [p["file_path"] for p in tm.posters("movie", 1, languages=langs)]  # noqa: E731
    assert order("null,fr,en") == ["/nt2.jpg", "/nt1.jpg", "/fr2.jpg", "/fr1.jpg", "/en1.jpg"]
    assert seen["langs"] == "null,fr,en"
    assert order("fr,null") == ["/fr2.jpg", "/fr1.jpg", "/nt2.jpg", "/nt1.jpg", "/en1.jpg"]
    assert all("code" not in p for p in tm.posters("movie", 1, languages="en"))

    assert _config.defaults()["tmdb_languages"] == "null,fr,en"
    assert _config.tmdb_languages(" FR, null ,fr; de, xxx") == "fr,null,de"
    assert _config.tmdb_languages("") == "null,fr,en"


def test_old_default_language_order_follows_new_default(tmp_path, monkeypatch):
    from app import config as _config
    monkeypatch.setattr(_config, "DATA_DIR", tmp_path)
    _config.restore({"tmdb_languages": "fr,en,null"})
    assert _config.load()["tmdb_languages"] == "null,fr,en"  # ancienne valeur par défaut
    _config.restore({"tmdb_languages": "en,fr"})
    assert _config.load()["tmdb_languages"] == "en,fr"  # un choix personnel est gardé
    assert _config.save({"tmdb_languages": "de, null"})["tmdb_languages"] == "de,null"


def test_tmdb_min_width_and_sort():
    """Les petites affiches sont marquées `small` ; le tri après la langue suit le réglage."""
    import httpx as _httpx
    from app import config as _config
    from app.tmdb import Tmdb

    rows = [
        {"file_path": "/a.jpg", "iso_639_1": None, "vote_average": 9, "vote_count": 2, "width": 800},
        {"file_path": "/b.jpg", "iso_639_1": None, "vote_average": 5, "vote_count": 40, "width": 2000},
        {"file_path": "/c.jpg", "iso_639_1": None, "vote_average": 7, "vote_count": 10, "width": 1400},
    ]
    tm = Tmdb("k", transport=_httpx.MockTransport(lambda req: _httpx.Response(200, json={"posters": rows})))
    order = lambda **kw: [p["file_path"] for p in tm.posters("movie", 1, languages="null", **kw)]  # noqa: E731
    assert order(sort="rating") == ["/a.jpg", "/c.jpg", "/b.jpg"]
    assert order(sort="votes") == ["/b.jpg", "/c.jpg", "/a.jpg"]
    assert order(sort="size") == ["/b.jpg", "/c.jpg", "/a.jpg"]
    small = {p["file_path"]: p["small"] for p in tm.posters("movie", 1, languages="null", min_width=1000)}
    assert small == {"/a.jpg": True, "/b.jpg": False, "/c.jpg": False}
    assert not any(p["small"] for p in tm.posters("movie", 1, languages="null", min_width=0))
    assert _config._clean("tmdb_min_width", "1500") == 1500 and _config._clean("tmdb_min_width", "123") == 1000
    assert _config._clean("tmdb_sort", "votes") == "votes" and _config._clean("tmdb_sort", "x") == "rating"
    assert _config.defaults()["tmdb_min_width"] == 1000


def _png(w=400, h=600):
    b = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(b, "PNG")
    return b.getvalue()


def test_manual_download_is_safe(monkeypatch):
    """Adresse publique seulement, redirections revérifiées, taille limitée, vraie image."""
    from app import manual
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(k, raising=False)
    public = lambda host, port: [(2, 1, 6, "", ("93.184.216.34", 0))]  # noqa: E731
    local = lambda host, port: [(2, 1, 6, "", ("192.168.1.10", 0))]  # noqa: E731
    resolver = lambda host, port: (local if host in ("nas.lan", "127.0.0.1") else public)(host, port)  # noqa: E731

    def handler(req):
        if req.url.path == "/redir":
            return httpx.Response(302, headers={"location": "http://nas.lan/secret.png"})
        if req.url.path == "/ok.png":
            return httpx.Response(200, content=_png())
        if req.url.path == "/big":
            return httpx.Response(200, content=b"x" * (manual.MAX_BYTES + 10))
        return httpx.Response(404)

    seen = []
    t = httpx.MockTransport(lambda req: seen.append((req.url.host, req.headers["host"], req.extensions.get("sni_hostname"))) or handler(req))
    assert manual.download("https://example.org/ok.png", transport=t, resolve=resolver) == _png()
    # l'adresse vérifiée est celle contactée (pas de seconde résolution du nom) ; le nom reste pour Host et TLS
    assert seen[-1] == ("93.184.216.34", "example.org", "example.org")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.lan:3128")  # derrière un proxy, c'est lui qui résout le nom
    assert manual.download("https://example.org/ok.png", transport=t, resolve=resolver) == _png()
    assert seen[-1][0] == "example.org"
    monkeypatch.delenv("HTTPS_PROXY")
    for url, msg in [("http://nas.lan/a.png", "publiques"), ("http://127.0.0.1/a.png", "publiques"),
                     ("https://example.org/redir", "publiques"), ("ftp://example.org/a.png", "http"),
                     ("file:///etc/passwd", "http"), ("https://example.org/big", "lourde"),
                     ("https://example.org/missing", "404")]:
        with pytest.raises(ValueError, match=msg):
            manual.download(url, transport=t, resolve=resolver)
    with pytest.raises(ValueError, match="lisible"):
        manual.check_image(b"<html>pas une image</html>")
    with pytest.raises(ValueError, match="petite"):
        manual.check_image(_png(50, 80))


def test_manual_images_in_the_fiche(env, monkeypatch):
    """Ajout par adresse ou fichier, liste dans la fiche, aperçu, écriture, suppression."""
    from app import manual
    client, tmp, imp, calls = env
    client.post("/api/scan")
    monkeypatch.setattr(manual, "download", lambda url: _png())
    r = client.post("/api/items/10/manual/url", json={"url": "https://example.org/dune.png"})
    assert r.status_code == 200, r.text
    ref = r.json()["ref"]
    assert ref.startswith("10/") and r.json()["width"] == 400
    # le même fichier envoyé à nouveau ne fait pas de doublon
    r2 = client.post("/api/items/10/manual/upload", files={"file": ("x.png", _png(), "image/png")})
    assert r2.json()["ref"] == ref
    assert [i["ref"] for i in client.get("/api/items/10/manual").json()["images"]] == [ref]
    bad = client.post("/api/items/10/manual/upload", files={"file": ("x.txt", b"bonjour", "text/plain")})
    assert bad.status_code == 400 and "image" in bad.json()["detail"]
    assert client.post("/api/items/999/manual/url", json={"url": "https://example.org/a.png"}).status_code == 404
    assert client.get("/api/manual/image", params={"ref": ref, "w": 100}).status_code == 200
    assert client.get("/api/manual/image", params={"ref": "../../settings"}).status_code == 400
    assert client.post("/api/preview", json={"source": {"kind": "manual", "ref": ref}, "style": {}}).status_code == 200
    a = client.post("/api/apply", json={"item_id": "10", "source": {"kind": "manual", "ref": ref}, "style": None, "dry_run": False})
    assert a.status_code == 200 and (tmp / "films" / "Dune (2021)" / "poster.png").read_bytes() == _png()
    assert client.delete("/api/manual", params={"ref": ref}).json() == {"ok": True}
    assert client.get("/api/items/10/manual").json()["images"] == []


def test_orphans_listed_and_deleted(env):
    """Journal, sauvegardes et images ajoutées d'un titre disparu d'Emby ; jamais ceux d'un titre présent."""
    from app import config as _config
    from app import db
    client, tmp, imp, calls = env
    client.post("/api/scan")
    data = _config.DATA_DIR
    for item_id, name in (("990", "Film disparu"), ("991", "Dune")):
        db.add_history(item_id, name, "tmdb:/x.jpg", "file", {"file": None})
        (data / "backups" / item_id).mkdir(parents=True, exist_ok=True)
        (data / "backups" / item_id / "folder.jpg").write_bytes(b"x" * 100)
    (data / "manual" / "990").mkdir(parents=True, exist_ok=True)
    (data / "manual" / "990" / ("0" * 16 + ".png")).write_bytes(_png())
    db.set_decision("990", "ignored")
    found = {o["item_id"]: o for o in client.get("/api/orphans").json()["orphans"]}
    assert "10" not in found and "20" not in found
    assert found["990"]["name"] == "Film disparu" and found["990"]["files"] == 2 and not found["990"]["same_name"]
    assert found["991"]["same_name"]  # un titre du même nom existe encore : peut-être réapparu sous un autre identifiant
    r = client.post("/api/orphans/delete", json={"item_ids": ["990", "10"]}).json()
    assert r["removed"] == 1 and r["files"] == 2
    assert not (data / "backups" / "990").exists() and not (data / "manual" / "990").exists()
    assert "990" not in db.decisions() and all(h["item_id"] != "990" for h in db.all_history())
    left = {o["item_id"] for o in client.get("/api/orphans").json()["orphans"]}
    assert "990" not in left and "991" in left
    client.post("/api/orphans/delete", json={"item_ids": ["991"]})


def _logo_png():
    im = Image.new("RGBA", (500, 200), (0, 0, 0, 0))
    im.paste(Image.new("RGBA", (300, 80), (0, 220, 0, 255)), (100, 60))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def test_logos_in_candidates_and_preview(env, monkeypatch):
    """Logos TMDB : ceux du film dans la même réponse ; pour une saison, ceux de la série (une requête de plus).
    Le logo choisi remplace le texte 1 à l'aperçu ; un logo SVG ou une référence étrange sont refusés."""
    from app.tmdb import Tmdb
    client, *_ = env
    client.post("/api/scan")
    seen = []
    logos = [{"file_path": "/fr.png", "iso_639_1": "fr", "width": 500, "height": 200, "vote_average": 5},
             {"file_path": "/en.png", "iso_639_1": "en", "width": 500, "height": 200, "vote_average": 9},
             {"file_path": "/vec.svg", "iso_639_1": "fr", "width": 500, "height": 200, "vote_average": 9}]

    def tmdb(req):
        seen.append(req.url.path)
        if req.url.path == "/3/search/tv":
            return httpx.Response(200, json={"results": [{"id": 95396}]})
        if req.url.path.endswith("/season/1/images"):
            return httpx.Response(200, json={"posters": [{"file_path": "/s1.jpg", "width": 1000, "height": 1500}]})
        return httpx.Response(200, json={"posters": [{"file_path": "/p.jpg", "width": 1000, "height": 1500}], "logos": logos})

    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb("k", transport=httpx.MockTransport(tmdb)))
    client.put("/api/settings", json={"tmdb_languages": "null,fr,en"})
    r = client.get("/api/items/10/candidates").json()
    assert [l["file_path"] for l in r["logos"]] == ["/fr.png", "/en.png"]  # ordre des langues, pas de SVG
    assert [p for p in seen if p.endswith("/images")] == ["/3/movie/438631/images"]  # + le nom (gardé 30 jours)
    seen.clear()
    r = client.get("/api/items/21/candidates").json()
    assert [p["file_path"] for p in r["tmdb"]] == ["/s1.jpg"] and len(r["logos"]) == 2
    assert seen == ["/3/search/tv", "/3/tv/95396/season/1/images", "/3/tv/95396/images"]
    assert r["match"]["source"] == "guess" and r["match"]["series"] is True

    images = {"/t/p/original/fr.png": _logo_png()}
    real_get = httpx.get
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, content=images[httpx.URL(url).path],
                                                                     request=httpx.Request("GET", url))
                        if "image.tmdb.org" in str(url) else real_get(url, **kw))
    style = {"texts": [{"text": "DUNE", "size": 200, "color": "#ff0000", "position": "middle", "shadow": False}],
             "logo": {"enabled": True, "ref": "/fr.png", "width": 60, "height": 20, "position": "middle", "shadow": False}}
    src = {"kind": "emby", "ref": "10"}
    im = Image.open(io.BytesIO(client.post("/api/preview", json={"source": src, "style": style}).content))
    px = list(im.get_flattened_data())
    assert sum(1 for p in px if p[1] > 150 and p[0] < 80) > 200 and sum(1 for p in px if p[0] > 180 and p[1] < 90) == 0
    for bad in ("/vec.svg", "../x.png", "http://evil/x.png"):
        r = client.post("/api/preview", json={"source": src, "style": {**style, "logo": {**style["logo"], "ref": bad}}})
        assert r.status_code == 400
    assert client.post("/api/preview", json={"source": {"kind": "emby", "ref": "../Users"}, "style": {}}).status_code == 400


def test_season_poster_from_series_with_number(env):
    """Une saison prend l'affiche de sa série comme fond, avec le numéro de saison par-dessus."""
    client, tmp, imp, calls = env
    client.post("/api/scan")
    style = {"season": {"enabled": True, "text": "SAISON {n}", "number": 1, "size": 200, "color": "#ff0000",
                        "position": "middle", "shadow": False}}
    r = client.post("/api/apply", json={"item_id": "21", "source": {"kind": "emby", "ref": "20"}, "style": style,
                                        "mode": "file"}).json()
    assert r["dry_run"] is False
    written = Image.open(Path(r["detail"]["file"]["written"]))
    assert sum(1 for p in written.resize((250, 375)).get_flattened_data() if p[0] > 180 and p[1] < 90) > 50
    assert client.get("/api/history").json()[0]["source"] == "emby:20"


def test_tmdb_match_chosen_in_the_fiche(env, monkeypatch):
    """Correspondance TMDB : d'après Emby (nom lu une fois), devinée, ou choisie dans la fiche ; pour une saison,
    le choix vaut pour la série. Rien n'est écrit dans Emby. Filtre « Sans correspondance TMDB »."""
    from app.tmdb import Tmdb
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    seen = []
    names = {"/3/movie/438631": {"id": 438631, "title": "Dune", "release_date": "2021-09-15"},
             "/3/movie/841": {"id": 841, "title": "Dune", "release_date": "1984-12-14"},
             "/3/tv/95396": {"id": 95396, "name": "Severance", "first_air_date": "2022-02-17"}}

    def tmdb(req):
        seen.append((req.url.path, dict(req.url.params)))
        if req.url.path == "/3/search/tv":
            return httpx.Response(200, json={"results": [
                {"id": 95396, "name": "Severance", "original_name": "Severance", "first_air_date": "2022-02-17",
                 "poster_path": "/sev.jpg", "overview": "Mark dirige une équipe."},
                {"id": 7, "name": "Severance bis", "poster_path": "../x", "first_air_date": ""}, {"id": "x"}]})
        if req.url.path in names:
            return httpx.Response(200, json=names[req.url.path])
        if req.url.path.endswith("/images"):
            return httpx.Response(200, json={"posters": [{"file_path": "/p.jpg", "width": 1000, "height": 1500}]})
        return httpx.Response(404)
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb("k", transport=httpx.MockTransport(tmdb)))

    m = client.get("/api/items/10/candidates").json()["match"]
    assert (m["source"], m["id"], m["title"], m["year"], m["kind"]) == ("emby", 438631, "Dune", 2021, "movie")
    seen.clear()
    assert client.get("/api/items/10/candidates").json()["match"]["title"] == "Dune"
    assert [p for p, _ in seen] == ["/3/movie/438631/images"]  # le nom est gardé

    # La série n'a pas de numéro dans Emby : devinée, et dans le filtre.
    m = client.get("/api/items/21/candidates").json()["match"]
    assert (m["source"], m["id"], m["series"], m["query"], m["query_year"]) == ("guess", 95396, True, "Severance", 2022)
    r = client.get("/api/items?status=all&notmdb=true").json()
    assert r["counts"]["notmdb"] == 1 and [i["id"] for i in r["items"]] == ["20"]

    seen.clear()
    r = client.get("/api/items/21/tmdb/search", params={"q": "Severance", "year": 2022}).json()["results"]
    assert seen[0][0] == "/3/search/tv" and seen[0][1]["first_air_date_year"] == "2022"
    assert r[0] == {"id": 95396, "title": "Severance", "original": "Severance", "year": 2022,
                    "thumb": "https://image.tmdb.org/t/p/w92/sev.jpg", "overview": "Mark dirige une équipe."}
    assert r[1]["thumb"] == "" and r[1]["year"] is None and len(r) == 2  # chemin d'image refusé, numéro invalide écarté
    assert client.get("/api/items/21/tmdb/search", params={"q": " "}).status_code == 400

    # Choisie depuis la saison : gardée sur la série, utilisée pour ses saisons ; plus dans le filtre.
    assert client.post("/api/items/21/tmdb", json={"tmdb": 95396}).json()["ok"]
    seen.clear()
    c = client.get("/api/items/21/candidates").json()
    assert (c["match"]["source"], c["match"]["title"], c["match"]["year"]) == ("manual", "Severance", 2022)
    assert seen[0][0] == "/3/tv/95396/season/1/images" and "/3/search/tv" not in [p for p, _ in seen]
    assert client.get("/api/items/20/candidates").json()["match"]["source"] == "manual"
    assert client.get("/api/items?status=all&notmdb=true").json()["counts"]["notmdb"] == 0

    # Un film mal identifié : l'autre numéro sert partout (affiches, Fanart.tv) ; Emby garde le sien.
    assert client.post("/api/items/10/tmdb", json={"tmdb": 841}).json()["ok"]
    c = client.get("/api/items/10/candidates").json()
    assert (c["match"]["source"], c["match"]["id"], c["match"]["emby"], c["match"]["year"]) == ("manual", 841, 438631, 1984)
    assert c["tmdb_id"] == 841 and client.get("/api/items/10").json()["tmdb"] == 841
    assert not calls["posts"] and not calls["refresh"]  # rien n'est écrit dans Emby
    # Revenir au numéro d'Emby : le rechoisir, ou l'oublier.
    client.post("/api/items/10/tmdb", json={"tmdb": 438631})
    assert client.get("/api/items/10/candidates").json()["match"]["source"] == "emby"
    client.post("/api/items/10/tmdb", json={"tmdb": 841})
    client.post("/api/items/10/tmdb", json={"tmdb": None})
    assert client.get("/api/items/10").json()["tmdb"] == 438631

    r = client.post("/api/items/10/tmdb", json={"tmdb": 999})
    assert r.status_code == 400 and "inconnu" in r.json()["detail"]
    assert client.post("/api/items/10/tmdb", json={"tmdb": -1}).status_code == 400
    assert client.post("/api/items/nope/tmdb", json={"tmdb": 1}).status_code == 404

    # Un choix pour un titre disparu d'Emby est un orphelin, effacé avec le reste.
    db.set_tmdb_match("gone", 5, "X", 2000)
    assert "gone" in [o["item_id"] for o in client.get("/api/orphans").json()["orphans"]]
    client.post("/api/orphans/delete", json={"item_ids": ["gone"]})
    assert "gone" not in db.tmdb_match_ids()

    # TMDB coupé ou sans clé : pas d'encart.
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb(""))
    assert client.get("/api/items/21/candidates").json()["match"] is None


def _fresh_data(client, tmp, imp, monkeypatch):
    """Dossier de données vide pour ce test (le dossier partagé garde le journal des autres tests)."""
    from app import db
    monkeypatch.setattr(config, "DATA_DIR", tmp / "data-own")
    db.init()
    client.put("/api/settings", json={"dry_run": False, "write_mode": "both", "import_dir": str(imp),
                                      "emby_url": "http://emby:8096", "emby_key": "key"})


def test_coverage_by_library_and_scan_history(env, monkeypatch):
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    assert client.get("/api/coverage").json()["scans"] == []
    client.post("/api/scan")
    client.post("/api/apply", json={"item_id": "10", "source": {"kind": "emby", "ref": "10"}, "style": {}, "mode": "file"})
    client.post("/api/items/20/decision", json={"status": "ignored"})
    d = client.get("/api/coverage").json()
    libs = {r["library"]: r for r in d["libraries"]}
    assert libs["Films"] == {"library": "Films", "total": 1, "done": 1, "todo": 0, "redhead": 0, "ignored": 0, "missing": 0}
    assert libs["Séries"] == {"library": "Séries", "total": 2, "done": 0, "todo": 1, "redhead": 0, "ignored": 1, "missing": 2}
    assert d["total"]["total"] == 3 and d["total"]["done"] == 1 and d["total"]["missing"] == 2
    s = d["scans"][0]
    assert (s["total"], s["added"], s["removed"], s["error"], s["auto"]) == (3, 3, 0, None, False)
    assert d["next_scan"] is None  # scan automatique coupé par défaut
    client.put("/api/settings", json={"scan_every": 6})
    nxt = client.get("/api/coverage").json()["next_scan"]
    assert abs(nxt - (d["last_scan"] + 6 * 3600)) < 1
    client.put("/api/settings", json={"scan_every": 0})

    def down(cfg=None):
        raise ValueError("URL d'Emby non renseignée")

    real = deps.make_emby
    deps.make_emby = down
    try:
        assert client.post("/api/scan").status_code == 400
    finally:
        deps.make_emby = real
    client.post("/api/scan")
    scans = client.get("/api/coverage").json()["scans"]
    assert scans[1]["error"] == "URL d'Emby non renseignée" and scans[1]["total"] is None
    assert (scans[0]["added"], scans[0]["removed"], scans[0]["error"]) == (0, 0, None)


def _wait_restore(client):
    import time as _t
    for _ in range(200):
        st = client.get("/api/restore-all").json()["state"]
        if not st["running"]:
            return st
        _t.sleep(0.02)
    raise AssertionError("restauration jamais terminée")


def test_restore_all_by_library(env, monkeypatch):
    """Tout restaurer : simulation qui n'écrit rien, puis restauration d'une seule bibliothèque en tâche de fond."""
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    dune = tmp / "films" / "Dune (2021)" / "poster.jpg"
    season = tmp / "series" / "Severance" / "season01-poster.jpg"
    for item in ("10", "21", "10"):
        r = client.post("/api/apply", json={"item_id": item, "source": {"kind": "emby", "ref": "10"}, "style": {}, "mode": "file"})
        assert r.json()["dry_run"] is False
    assert dune.exists()
    info = client.get("/api/restore-all").json()
    assert (info["titles"], info["entries"], info["libraries"]) == (2, 3, ["Films", "Séries"])
    films = client.get("/api/restore-all?library=Films").json()
    assert (films["titles"], films["entries"]) == (1, 2)

    # Simulation (réglage ou demande) : rien n'est écrit.
    r = client.post("/api/restore-all", json={"library": "Films", "dry_run": True}).json()
    assert r == {"dry_run": True, "titles": 1, "entries": 2, "names": ["Dune"]}
    assert dune.exists() and client.get("/api/restore-all?library=Films").json()["titles"] == 1

    r = client.post("/api/restore-all", json={"library": "Films", "dry_run": False}).json()
    assert r == {"dry_run": False, "started": True, "titles": 1}
    st = _wait_restore(client)
    assert (st["total"], st["done"], st["entries"], st["errors"], st["library"]) == (1, 1, 2, [], "Films")
    assert not dune.exists()  # pas d'affiche avant Postero : le fichier écrit est retiré
    assert season.exists()  # l'autre bibliothèque n'est pas touchée
    assert client.get("/api/restore-all").json()["titles"] == 1
    assert client.post("/api/restore-all", json={"library": "Films", "dry_run": False}).status_code == 400


def _wait_job(client, url):
    import time as _t
    for _ in range(200):
        st = client.get(url).json()["state"]
        if not st["running"]:
            return st
        _t.sleep(0.02)
    raise AssertionError("tâche jamais terminée")


def test_import_batch(env, monkeypatch):
    """Appliquer en lot : simulation qui liste et n'écrit rien ; titre à plusieurs affiches laissé de côté ;
    puis pose en tâche de fond, telles quelles, avec journal."""
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    poster = _jpeg()
    (imp / "Dune (2021).jpg").write_bytes(poster)
    (imp / "Severance (2022) - Season 1.jpg").write_bytes(_jpeg())
    (imp / "Severance (2022) - S01.jpg").write_bytes(_jpeg())  # deux affiches possibles pour la saison 1
    client.post("/api/import/rescan")
    info = client.get("/api/import/batch").json()
    assert (info["titles"], info["skipped"]) == (1, 1)
    assert client.get("/api/import/batch?library=Séries").json()["titles"] == 0

    r = client.post("/api/import/batch", json={"dry_run": True}).json()
    assert r["dry_run"] is True and r["titles"] == 1
    assert r["plan"][0]["name"] == "Dune" and r["plan"][0]["file"] == "Dune (2021).jpg"
    assert r["plan"][0]["target"].endswith("Dune (2021)/poster.*")
    assert r["skipped"][0]["name"] == "Severance — Season 1" and r["skipped"][0]["count"] == 2
    dune = tmp / "films" / "Dune (2021)" / "poster.jpg"
    assert not dune.exists() and client.get("/api/history").json() == []

    # Sélection de la Médiathèque (source « Importées ») : ces titres seulement ; une série emmène ses saisons.
    items = {i["name"]: i["id"] for i in client.get("/api/items?status=all&n=100").json()["items"]}
    sel = client.post("/api/import/batch", json={"dry_run": True, "ids": [items["Severance"]]}).json()
    assert (sel["titles"], sel["skipped"][0]["name"]) == (0, "Severance — Season 1")
    assert client.post("/api/import/batch", json={"dry_run": True, "ids": [items["Dune"]]}).json()["titles"] == 1
    assert client.post("/api/import/batch", json={"dry_run": False, "ids": [items["Severance"]]}).status_code == 400

    r = client.post("/api/import/batch", json={"dry_run": False}).json()
    assert r == {"dry_run": False, "started": True, "titles": 1, "skipped": 1}
    st = _wait_job(client, "/api/import/batch")
    assert (st["done"], st["entries"], st["errors"]) == (1, 1, [])
    assert dune.read_bytes() == poster  # telle quelle
    h = client.get("/api/history").json()
    assert len(h) == 1 and h[0]["source"] == "import:Dune (2021).jpg"
    assert client.get("/api/import/batch").json()["titles"] == 0  # Dune est maintenant « remplacé »
    assert client.post("/api/import/batch", json={"dry_run": False}).status_code == 400


def test_quality_read_from_emby_streams():
    """Badges : qualité déduite des flux qu'Emby donne au scan (films seulement)."""
    v4k = {"Type": "Video", "Width": 3840, "Height": 1600, "VideoRange": "HDR 10", "DisplayTitle": "4K HEVC HDR"}
    dv = {"Type": "Video", "Width": 3840, "Height": 2160, "VideoRange": "HDR", "DisplayTitle": "4K Dolby Vision", "VideoRangeType": "DOVIWithHDR10"}
    atmos = {"Type": "Audio", "DisplayTitle": "Anglais TrueHD 7.1 Atmos"}
    hd = {"Type": "Video", "Width": 1920, "Height": 800, "VideoRange": "SDR", "DisplayTitle": "1080p H264"}
    movie = lambda *s: {"Type": "Movie", "MediaStreams": list(s)}
    assert catalog._quality(movie(v4k)) == ["4K", "HDR"]
    assert catalog._quality(movie(dv, atmos)) == ["4K", "HDR", "DV", "ATMOS"]
    assert catalog._quality(movie(hd, {"Type": "Audio", "DisplayTitle": "Français AC3 5.1"})) == []
    assert catalog._quality({"Type": "Series", "MediaStreams": [v4k]}) == []
    assert catalog._quality({"Type": "Movie"}) == []


def test_series_seasons_for_the_group_dialog(env, monkeypatch):
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    r = client.get("/api/items/20/seasons").json()
    assert [(s["id"], s["idx"]) for s in r] == [("21", 1)]
    assert client.get("/api/items/10/seasons").status_code == 404


def test_collections_scanned_and_written_by_api_only(env, monkeypatch):
    """Collections Emby : type BoxSet dans la grille, affiches de saga TMDB, écriture par l'API seulement
    (même en mode fichier), avec sauvegarde de l'affiche actuelle ; ThePosterDB n'est pas interrogé."""
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    calls["libs"].append({"Name": "Collections", "CollectionType": "boxsets", "ItemId": "L9"})
    calls["items"]["L9"] = [{"Id": "90", "Type": "BoxSet", "Name": "Dune - Saga", "Path": "/config/collections/Dune [boxset]",
                             "ImageTags": {"Primary": "t"}}]
    assert client.post("/api/scan").json()["counts"]["BoxSet"] == 1
    r = client.get("/api/items?type=BoxSet").json()
    assert [i["id"] for i in r["items"]] == ["90"] and "Collections" in r["libraries"]
    d = client.get("/api/items/90").json()
    assert "API d'Emby" in d["target"]["api_only"]

    from app.tmdb import Tmdb
    seen = []

    def tmdb(req):
        seen.append((req.url.path, dict(req.url.params)))
        if req.url.path == "/3/search/collection":
            return httpx.Response(200, json={"results": [{"id": 726871}]})
        if req.url.path == "/3/collection/726871/images":
            return httpx.Response(200, json={"posters": [{"file_path": "/saga.jpg", "iso_639_1": "fr", "width": 1000,
                                                          "height": 1500, "vote_average": 5}]})
        return httpx.Response(404)
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb("k", transport=httpx.MockTransport(tmdb)))
    c = client.get("/api/items/90/candidates").json()
    assert seen[0][1]["query"] == "Dune" and "year" not in seen[0][1]
    assert [p["file_path"] for p in c["tmdb"]] == ["/saga.jpg"]

    client.put("/api/settings", json={"tpdb_enabled": True})
    assert client.get("/api/items/90/tpdb").json()["unsupported"] is True
    client.put("/api/settings", json={"tpdb_enabled": False})

    (imp / "Dune - Saga.jpg").write_bytes(_jpeg())
    client.post("/api/import/rescan")
    plan = client.post("/api/apply", json={"item_id": "90", "source": {"kind": "import", "ref": "Dune - Saga.jpg"},
                                           "mode": "file", "dry_run": True}).json()["plan"]
    assert plan["mode"] == "api" and "file" not in plan
    r = client.post("/api/apply", json={"item_id": "90", "source": {"kind": "import", "ref": "Dune - Saga.jpg"},
                                        "mode": "file", "dry_run": False}).json()
    assert r["detail"]["api"] is True and r["detail"]["file"] is None and r["detail"]["emby_backup"]
    assert calls["posts"][-1][0] == "/emby/Items/90/Images/Primary"
    assert client.post(f"/api/history/{r['history_id']}/restore").status_code == 200
    assert len(calls["posts"]) == 2  # l'affiche d'avant renvoyée à Emby


def test_fanart_posters_by_language_cached_and_safe(env, monkeypatch):
    """Fanart.tv : rien sans clé ; films par TMDB, saisons par TVDB de la série ; ordre des langues
    (« 00 » = sans texte) puis « j'aime » ; réponse gardée ; seules les images d'assets.fanart.tv sont lues."""
    from app import fanart
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    calls["items"]["L2"][0]["ProviderIds"] = {"Tvdb": "371980"}
    client.post("/api/scan")
    assert client.get("/api/items/10/fanart").json() == {"enabled": False, "results": []}
    client.put("/api/settings", json={"fanart_key": "fk", "tmdb_languages": "null,fr,en"})
    assert client.get("/api/settings").json()["fanart_key_set"] is True
    assert "fanart_key" not in client.get("/api/settings").json()

    A = "https://assets.fanart.tv/fanart"
    seen = []

    def server(req):
        seen.append(req.url.path)
        assert req.url.params["api_key"] == "fk"
        if req.url.path == "/v3/movies/438631":
            return httpx.Response(200, json={"movieposter": [
                {"id": "1", "url": f"{A}/movies/438631/movieposter/en.jpg", "lang": "en", "likes": "9"},
                {"id": "2", "url": f"{A}/movies/438631/movieposter/fr.jpg", "lang": "fr", "likes": "1"},
                {"id": "3", "url": f"{A}/movies/438631/movieposter/no.jpg", "lang": "00", "likes": "0"},
                {"id": "4", "url": "https://evil.example/x.jpg", "lang": "fr", "likes": "99"},
                {"id": "5", "url": f"{A}/movies/438631/movieposter/fr2.jpg", "lang": "fr", "likes": "5"}]})
        if req.url.path == "/v3/tv/371980":
            return httpx.Response(200, json={"tvposter": [{"url": f"{A}/tv/371980/tvposter/a.jpg", "lang": "en", "likes": "3"}],
                                             "seasonposter": [
                {"url": f"{A}/tv/371980/seasonposter/s1.jpg", "lang": "en", "likes": "2", "season": "1"},
                {"url": f"{A}/tv/371980/seasonposter/s2.jpg", "lang": "en", "likes": "8", "season": "2"}]})
        return httpx.Response(404)
    real = fanart.Fanart
    monkeypatch.setattr(deps, "make_fanart", lambda cfg=None: real("fk", transport=httpx.MockTransport(server)))

    r = client.get("/api/items/10/fanart").json()
    assert [p["url"].rsplit("/", 1)[1] for p in r["results"]] == ["no.jpg", "fr2.jpg", "fr.jpg", "en.jpg"]
    assert r["results"][0]["thumb"].startswith("https://assets.fanart.tv/preview/") and r["cached"] is False
    assert client.get("/api/items/10/fanart").json()["cached"] is True and seen == ["/v3/movies/438631"]
    s = client.get("/api/items/21/fanart").json()["results"]
    assert [p["url"].rsplit("/", 1)[1] for p in s] == ["s1.jpg"]
    assert [p["url"].rsplit("/", 1)[1] for p in client.get("/api/items/20/fanart").json()["results"]] == ["a.jpg"]

    bad = client.post("/api/preview", json={"source": {"kind": "fanart", "ref": "https://evil.example/x.jpg"}})
    assert bad.status_code == 400
    with pytest.raises(ValueError):
        fanart.fetch_image("https://assets.fanart.tv.evil.example/fanart/movies/1/movieposter/a.jpg")


def test_notifications_after_auto_scan_and_on_errors(env, monkeypatch):
    """Apprise : nouveaux titres après un scan automatique (rien s'il n'y a rien de nouveau), une seule alerte
    par série d'échecs du scan, alerte sur pause ThePosterDB ; adresse secrète ; bouton Tester."""
    import time

    from app import db, notify
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    sent = []
    monkeypatch.setattr(notify, "_send", lambda urls, title, body: (sent.append((urls, title, body)), (True, "envoyée"))[1])
    monkeypatch.setattr(notify, "_spawn", lambda fn: fn())
    monkeypatch.setenv("PUBLIC_URL", "https://postero.example")
    catalog.AUTO.stop.set()
    try:
        client.put("/api/settings", json={"notify_url": " ntfys://ntfy.sh/sujet \n\n tgram://a/b ", "scan_every": 6})
        s = client.get("/api/settings").json()
        assert s["notify_url_set"] is True and "notify_url" not in s and s["notify_new"] is True

        def due():
            db.meta_set("last_scan", time.time() - 7 * 3600)
            db.meta_set("auto_scan_try", None)
        due()
        assert catalog.AUTO.run_once() is True and sent == []  # premier scan : tout est « nouveau », rien d'envoyé
        calls["items"]["L1"].append({"Id": "11", "Type": "Movie", "Name": "Arrival", "ProductionYear": 2016, "Path": "/x/a.mkv"})
        due()
        assert catalog.AUTO.run_once() is True
        assert len(sent) == 1 and sent[0][0] == ["ntfys://ntfy.sh/sujet", "tgram://a/b"]
        assert "1 nouveau titre" in sent[0][1] and "• Arrival" in sent[0][2] and "1 sans affiche" in sent[0][2]
        assert sent[0][2].endswith("https://postero.example/")
        due()
        catalog.AUTO.run_once()
        assert len(sent) == 1  # rien de nouveau : rien d'envoyé

        def down(cfg=None):
            raise ValueError("Emby injoignable")
        monkeypatch.setattr(deps, "make_emby", down)
        due()
        catalog.AUTO.run_once()
        due()
        catalog.AUTO.run_once()
        assert [t for _, t, _ in sent[1:]] == ["Postero : scan automatique d'Emby raté"]  # une seule fois

        for fn in tpdb.ON_PAUSE:
            fn(429)
        assert sent[-1][1] == "Postero : ThePosterDB en pause" and "(429)" in sent[-1][2]
        client.put("/api/settings", json={"notify_errors": False})
        for fn in tpdb.ON_PAUSE:
            fn(403)
        assert len(sent) == 3

        r = client.post("/api/notify/test", json={"urls": ""}).json()
        assert r == {"ok": True, "detail": "envoyée"} and sent[-1][0] == ["ntfys://ntfy.sh/sujet", "tgram://a/b"]
        client.post("/api/notify/test", json={"urls": "discord://x/y"})
        assert sent[-1][0] == ["discord://x/y"]
    finally:
        client.put("/api/settings", json={"scan_every": 0})
        db.meta_set("auto_scan_error", None)


def test_apprise_rejects_unknown_address():
    from app import notify
    ok, detail = notify._send(["pas-une-adresse"], "t", "b")
    assert ok is False and "non reconnue" in detail


def test_preset_never_keeps_text(env):
    """Un modèle de style garde les réglages des textes, jamais leur contenu (même pour un ancien modèle)."""
    client, *_ = env
    style = {"frame": {"enabled": True, "width": 20},
             "texts": [{"text": "12 Monkeys", "size": 90, "color": "#ffffff"}, {"text": "SAISON UNE", "size": 40}]}
    assert client.put("/api/presets/Neon", json=style).json()["ok"]
    got = client.get("/api/presets").json()["Neon"]
    assert got["texts"] == [{"size": 90, "color": "#ffffff"}, {"size": 40}]
    assert got["frame"] == {"enabled": True, "width": 20}
    db.save_preset("Ancien", style)  # enregistré avant la règle, texte compris
    assert all("text" not in t for t in client.get("/api/presets").json()["Ancien"]["texts"])


def test_preset_rename_and_logo_ref(env):
    """Réglages › Modèles de style : renommer (nom libre, pas de doublon) ; le logo d'un titre n'est jamais gardé."""
    client, *_ = env
    client.put("/api/presets/Neon", json={"frame": {"enabled": True}, "logo": {"enabled": True, "ref": "/abc.png"}})
    client.put("/api/presets/Noir", json={"frame": {"enabled": False}})
    assert client.get("/api/presets").json()["Neon"]["logo"] == {"enabled": True, "ref": ""}
    assert client.post("/api/presets/Neon/rename", json={"name": "  Néon bleu  "}).json()["ok"]
    names = client.get("/api/presets").json()
    assert "Néon bleu" in names and "Neon" not in names and "Noir" in names
    r = client.post("/api/presets/Noir/rename", json={"name": "Néon bleu"})
    assert r.status_code == 400 and "déjà" in r.json()["detail"]
    r = client.post("/api/presets/Absent/rename", json={"name": "X"})
    assert r.status_code == 400 and "Aucun modèle" in r.json()["detail"]
    assert client.post("/api/presets/Noir/rename", json={"name": " "}).status_code == 400
    assert client.post("/api/presets/Noir/rename", json={"name": "Noir"}).json()["ok"]  # même nom : rien ne change


def test_sample_poster_previews_but_never_applies(env):
    """L'affiche et le logo d'exemple servent aux aperçus des modèles, jamais à une pose ni à l'aperçu d'un titre."""
    client, tmp, imp, calls = env
    client.post("/api/scan")
    style = {"frame": {"enabled": True, "thickness": 20, "color": "#ffffff"},
             "logo": {"enabled": True, "ref": "sample", "width": 70, "height": 22, "position": "bottom"}}
    r = client.post("/api/preview", json={"source": {"kind": "sample"}, "style": style})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(r.content)).size[1] > 0
    # logo d'exemple sur une vraie affiche : refusé
    r = client.post("/api/preview", json={"source": {"kind": "emby", "ref": "10"}, "style": style})
    assert r.status_code == 400 and "exemple" in r.json()["detail"]
    # l'affiche d'exemple ne se pose pas, même en simulation
    for dry in (True, False):
        r = client.post("/api/apply", json={"item_id": "10", "source": {"kind": "sample"}, "style": None, "dry_run": dry})
        assert r.status_code == 400 and "exemple" in r.json()["detail"]
    r = client.post("/api/apply", json={"item_id": "10", "source": {"kind": "emby", "ref": "10"}, "style": style, "dry_run": False})
    assert r.status_code == 400
    assert calls["posts"] == [] and not (tmp / "films" / "Dune (2021)" / "poster.jpg").exists()


def test_history_rows_tell_library_type_and_retouches(env):
    client, tmp, imp, calls = env
    client.post("/api/scan")
    assert posters._retouches(None) == []
    assert posters._retouches({"frame": {"enabled": True}, "gradient": {"enabled": False},
                            "texts": [{"text": "Dune"}, {"text": " "}]}) == ["cadre", "texte"]
    # le logo remplace le texte 1 : sans autre texte, pas de « texte »
    assert posters._retouches({"logo": {"enabled": True}, "texts": [{"text": "Dune"}], "badges": {"enabled": True}}) == ["logo", "badges"]
    # texte coupé par son interrupteur : gardé dans le style, pas compté
    assert posters._retouches({"texts": [{"text": "Dune", "enabled": False}]}) == []


def test_disabled_text_is_not_drawn(env):
    """Un texte coupé (interrupteur) garde son contenu mais n'est pas posé sur l'affiche."""
    client, tmp, imp, calls = env
    client.post("/api/scan")
    src = {"kind": "emby", "ref": "10"}
    red = lambda style: sum(1 for p in Image.open(io.BytesIO(client.post(  # noqa: E731
        "/api/preview", json={"source": src, "style": style}).content)).get_flattened_data() if p[0] > 180 and p[1] < 90 and p[2] < 90)
    text = {"text": "DUNE", "size": 200, "color": "#ff0000", "position": "middle", "shadow": False}
    assert red({"texts": [text]}) > 200
    assert red({"texts": [{**text, "enabled": False}]}) == 0


def test_disabled_sources_are_never_queried(env, monkeypatch):
    """TMDB ou Fanart.tv coupés dans les Réglages : la clé reste enregistrée, mais aucune requête n'est faite
    (ni affiches, ni logos, ni test de clé) et la fiche sait qu'il faut masquer l'onglet."""
    from app import fanart
    from app.tmdb import Tmdb
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    seen = []

    def server(req):
        seen.append(req.url.path)
        return httpx.Response(200, json={"posters": [], "logos": []})
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb("k", transport=httpx.MockTransport(server)))
    monkeypatch.setattr(deps, "make_fanart", lambda cfg=None: fanart.Fanart("fk", transport=httpx.MockTransport(server)))
    client.put("/api/settings", json={"tmdb_key": "k", "fanart_key": "fk"})
    s = client.get("/api/settings").json()
    assert s["tmdb_enabled"] is True and s["fanart_enabled"] is True  # activées par défaut
    assert client.get("/api/items/10/candidates").json()["tmdb_enabled"] is True and seen
    seen.clear()
    client.put("/api/settings", json={"tmdb_enabled": False, "fanart_enabled": False})
    s = client.get("/api/settings").json()
    assert s["tmdb_key_set"] is True and s["fanart_key_set"] is True  # les clés sont gardées
    r = client.get("/api/items/10/candidates").json()
    assert r["tmdb_enabled"] is False and r["tmdb"] == [] and r["logos"] == []
    assert client.get("/api/items/10/fanart").json() == {"enabled": False, "results": []}
    assert client.post("/api/settings/test?part=sources").json() == {}
    assert seen == []


def test_settings_test_by_part(env, monkeypatch):
    """« Tester la connexion » ne teste que la partie ouverte ; la cause d'un échec est dite en quelques mots."""
    client, *_ = env
    from app import fanart
    from app.tmdb import Tmdb
    # Emby : le serveur de test ne connaît pas /System/Info → 404
    r = client.post("/api/settings/test?part=emby").json()
    assert list(r) == ["emby"] and r["emby"] == {"ok": False, "detail": "adresse introuvable (404)"}

    def emby_ok(req):
        if req.url.path.endswith("/Library/VirtualFolders"):
            return httpx.Response(200, json=[{"Name": "Films", "CollectionType": "movies", "ItemId": "L1"},
                                             {"Name": "Musique", "CollectionType": "music", "ItemId": "L7"}])
        return httpx.Response(200, json={"ServerName": "GuiguiFlix", "Version": "4.10.2.0"})
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Emby("http://emby:8096", "key", transport=httpx.MockTransport(emby_ok)))
    from app import db
    db.meta_set("library_kinds", None)
    db.meta_set("last_scan", None)
    assert client.post("/api/settings/test?part=emby").json()["emby"] == {"ok": True, "detail": "GuiguiFlix 4.10.2.0"}
    # Le test lit aussi les médiathèques et leur type : avant tout scan, « gérée » d'après le type d'Emby
    libs = {l["name"]: l for l in client.get("/api/emby/libraries").json()}
    assert libs["Films"]["kind"] == "movies" and libs["Films"]["managed"] and not libs["Films"]["scanned"]
    assert libs["Musique"]["kind"] == "music" and not libs["Musique"]["managed"]

    # Sources : TMDB sans clé ; Fanart.tv seulement si sa clé est renseignée
    client.put("/api/settings", json={"tmdb_key": "", "fanart_key": ""})
    r = client.post("/api/settings/test?part=sources").json()
    assert r == {"tmdb": {"ok": False, "detail": "clé non renseignée"}}
    client.put("/api/settings", json={"fanart_key": "fk"})
    real = fanart.Fanart
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb("k", transport=httpx.MockTransport(lambda req: httpx.Response(401))))
    monkeypatch.setattr(deps, "make_fanart", lambda cfg=None: real("fk", transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"name": "The Matrix"}) if req.url.path == "/v3/movies/603" else httpx.Response(404))))
    r = client.post("/api/settings/test?part=sources").json()
    assert r == {"tmdb": {"ok": False, "detail": "clé refusée (401)"}, "fanart": {"ok": True, "detail": "clé valide"}}
    monkeypatch.setattr(deps, "make_fanart", lambda cfg=None: real("fk", transport=httpx.MockTransport(lambda req: httpx.Response(401))))
    assert client.post("/api/settings/test?part=sources").json()["fanart"] == {"ok": False, "detail": "clé refusée"}

    # Sans partie : tout, avec le dossier d'import
    assert set(client.post("/api/settings/test").json()) == {"emby", "tmdb", "fanart", "import"}


def test_libraries_and_types_come_from_emby(env, monkeypatch):
    """Médiathèques et types lus dans Emby : ordre d'Emby, types d'après leur contenu, collections dans la médiathèque
    des collections d'Emby (son vrai nom), médiathèques sans film ni série signalées comme non gérées."""
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    libs, items = calls["libs"], calls["items"]
    libs[:] = [{"Name": "Animation", "CollectionType": "movies", "ItemId": "L5"}, *libs,
               {"Name": "Mes sagas", "CollectionType": "boxsets", "ItemId": "L4"},
               {"Name": "Special", "CollectionType": "homevideos", "ItemId": "L3"},
               {"Name": "Listes de lecture", "CollectionType": "playlists", "ItemId": "L6"}]
    saga = {"Id": "90", "Type": "BoxSet", "Name": "Dune - Saga", "Path": "/config/collections/Dune [boxset]"}
    items.update({"L5": [{"Id": "50", "Type": "Movie", "Name": "Coco", "Path": "/m/Coco.mkv"}, dict(saga)],
                  "L4": [saga], "L3": [], "L6": []})
    try:
        client.post("/api/scan")
        r = client.get("/api/items?status=all").json()
        # Les collections ont leur page : ni leur médiathèque ni leur type dans les filtres de la grille
        assert r["libraries"] == ["Animation", "Films", "Séries"]
        assert r["lib_types"] == {"Animation": ["Movie"], "Films": ["Movie"], "Séries": ["Series", "Season"]}
        assert r["types"] == ["Movie", "Series"]  # les saisons ne sont pas un type des filtres
        assert "ignored" not in r  # les non gérées ne sont plus dans les filtres, mais dans Réglages > Emby
        assert "90" not in {i["id"] for i in r["items"]}
        assert {i["id"]: i["library"] for i in client.get("/api/items?type=BoxSet&status=all").json()["items"]}["90"] == "Mes sagas"
        el = {l["name"]: l for l in client.get("/api/emby/libraries").json()}
        assert list(el) == ["Animation", "Films", "Séries", "Mes sagas", "Special", "Listes de lecture"]
        assert el["Special"] == {"name": "Special", "kind": "homevideos", "counts": {}, "managed": False, "scanned": True, "enabled": True}
        assert el["Animation"]["counts"] == {"Movie": 1} and el["Animation"]["kind"] == "movies"
        assert el["Séries"]["managed"] and set(el["Séries"]["counts"]) == {"Series", "Season"}
        # Une médiathèque coupée disparaît des filtres et des titres, mais reste listée dans Réglages > Emby
        client.put("/api/settings", json={"skip_libraries": ["Animation", "  ", "Animation"]})
        assert client.get("/api/settings").json()["skip_libraries"] == ["Animation"]
        r = client.get("/api/items?status=all").json()
        assert "Animation" not in r["libraries"] and "50" not in {i["id"] for i in r["items"]}
        assert client.get("/api/items/50").status_code == 404
        assert {l["name"]: l["enabled"] for l in client.get("/api/emby/libraries").json()}["Animation"] is False
        client.put("/api/settings", json={"skip_libraries": []})
        # Sans film ni série, le type « Films » disparaît des filtres
        items["L1"], items["L5"] = [], [dict(saga)]
        client.post("/api/scan")
        assert client.get("/api/items?status=all").json()["types"] == ["Series"]
    finally:
        for k in ("L3", "L4", "L5", "L6"):
            items.pop(k, None)


# --- remplir en lot ------------------------------------------------------------------
def _lot_wait(job):
    import time
    for _ in range(300):
        if not job.snapshot()["running"]:
            return job.snapshot()
        time.sleep(0.02)
    raise AssertionError("tâche de fond trop longue")


def _lot_servers(monkeypatch, seen):
    from app import fanart
    from app.tmdb import Tmdb

    def tmdb(req):
        seen.append(("tmdb", req.url.path))
        if req.url.path == "/3/search/tv":
            return httpx.Response(200, json={"results": [{"id": 95396}]})
        if req.url.path.endswith("/season/1/images"):
            return httpx.Response(200, json={"posters": [{"file_path": "/s1.jpg", "width": 2000, "height": 3000}]})
        return httpx.Response(200, json={
            "posters": [{"file_path": "/en.jpg", "iso_639_1": "en", "width": 2000, "height": 3000, "vote_average": 9},
                        {"file_path": "/petite.jpg", "iso_639_1": None, "width": 600, "height": 900, "vote_average": 9},
                        {"file_path": "/nu.jpg", "iso_639_1": None, "width": 2000, "height": 3000, "vote_average": 5}],
            "logos": [{"file_path": "/logo.png", "iso_639_1": "fr", "width": 500, "height": 200}]})

    def fan(req):
        seen.append(("fanart", req.url.path))
        if req.url.path == "/v3/movies/438631":
            return httpx.Response(200, json={"movieposter": [
                {"url": "https://assets.fanart.tv/fanart/movies/438631/movieposter/dune-fr.jpg", "lang": "fr", "likes": "3"},
                {"url": "https://assets.fanart.tv/fanart/movies/438631/movieposter/dune-de.jpg", "lang": "de", "likes": "9"}]})
        return httpx.Response(404)

    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb("k", transport=httpx.MockTransport(tmdb)))
    monkeypatch.setattr(deps, "make_fanart", lambda cfg=None: fanart.Fanart("fk", transport=httpx.MockTransport(fan)))

    def no_tpdb(*a, **kw):
        raise AssertionError("ThePosterDB ne doit jamais être interrogé en lot")
    monkeypatch.setattr(tpdb, "_client", no_tpdb)
    monkeypatch.setattr(tpdb, "find_for_item", no_tpdb)


def test_lot_options_counts(env, monkeypatch):
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    o = client.get("/api/lot/options?type=Movie").json()
    assert o["types"] == {"Movie": 1, "Series": 1, "Season": 1}
    assert o["libraries"] == [{"name": "Films", "n": 1}]  # seulement les médiathèques qui ont des films
    assert o["counts"] == {"todo": 1, "missing": 0, "all": 1}
    assert [s["id"] for s in o["sample"]] == ["10"] and o["sample"][0]["display"] == "Dune"
    o = client.get("/api/lot/options?type=Season&status=missing").json()
    assert o["counts"] == {"todo": 1, "missing": 1, "all": 1} and o["sample"] == []  # pas d'affiche Emby : pas d'aperçu
    # sélection de la Médiathèque (bouton « Affiches ») : ces titres, tous types confondus
    o = client.post("/api/lot/options", json={"ids": ["10", "20", "nope"]}).json()
    assert o["counts"]["all"] == 2 and [x["id"] for x in o["sample"]][:1] == ["10"]
    from app.routes import lot
    by_id = lot._by_id()
    assert [t["id"] for t in lot._lot_titles(by_id, lot.LotParams(ids=["20", "10", "10"], status="all"))] == ["20", "10"]
    client.post("/api/items/10/decision", json={"status": "ignored"})
    o = client.get("/api/lot/options?type=Movie&status=all").json()
    assert o["counts"]["all"] == 0 and "Movie" not in o["types"]  # un titre ignoré n'est jamais repris en lot
    assert "tmdb_key" not in json_dumps(o) and "fanart_key" not in json_dumps(o)


def json_dumps(o):
    import json
    return json.dumps(o)


def test_lot_analyse_tmdb_and_fanart(env, monkeypatch):
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    seen = []
    _lot_servers(monkeypatch, seen)
    client.put("/api/settings", json={"tmdb_key": "k", "fanart_key": "fk", "tmdb_enabled": True, "fanart_enabled": True,
                                      "tmdb_languages": "null,fr,en"})
    r = client.post("/api/lot/analyse", json={"type": "Movie", "engine": "both", "min_width": 1000, "logo": True}).json()
    assert r == {"started": True, "titles": 1}
    _lot_wait(r_lot.LOT_ANALYSE)
    s = client.get("/api/lot").json()
    row = s["rows"][0]
    assert row["id"] == "10" and row["logo"] == "/logo.png" and row["errors"] == []
    # Ordre des langues (sans texte, français, anglais), TMDB avant Fanart.tv ; la petite et l'allemande écartées
    assert [(c["source"], c["ref"].rsplit("/", 1)[-1]) for c in row["cands"]] == [
        ("tmdb", "nu.jpg"), ("fanart", "dune-fr.jpg"), ("tmdb", "en.jpg")]
    assert row["cands"][1]["thumb"].startswith("https://assets.fanart.tv/preview/")
    assert sorted(seen) == [("fanart", "/v3/movies/438631"), ("tmdb", "/3/movie/438631/images")]
    assert s["params"]["engine"] == "both" and s["analyse"]["total"] == 1
    assert client.get("/api/lot?since=1").json()["rows"] == []

    # Saison : recherche TMDB de la série, affiches de la saison ; Fanart.tv sans numéro TVDB : rien
    seen.clear()
    client.post("/api/lot/analyse", json={"type": "Season", "engine": "both", "language": "settings"})
    _lot_wait(r_lot.LOT_ANALYSE)
    row = client.get("/api/lot").json()["rows"][0]
    assert [c["ref"] for c in row["cands"]] == ["/s1.jpg"] and row["display"] == "Severance — Season 1"
    assert seen == [("tmdb", "/3/search/tv"), ("tmdb", "/3/tv/95396/season/1/images")]  # pas de logo demandé

    # Langue imposée : seulement celle-ci ; moteur Fanart.tv seul pour une collection : refusé
    client.post("/api/lot/analyse", json={"type": "Movie", "engine": "tmdb", "language": "en"})
    _lot_wait(r_lot.LOT_ANALYSE)
    assert [c["ref"] for c in client.get("/api/lot").json()["rows"][0]["cands"]] == ["/en.jpg"]
    assert client.post("/api/lot/analyse", json={"type": "BoxSet", "engine": "fanart"}).status_code == 400
    assert client.post("/api/lot/analyse", json={"type": "Movie", "engine": "tpdb"}).status_code == 422


def test_lot_apply_dry_run_then_real(env, monkeypatch):
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    seen = []
    _lot_servers(monkeypatch, seen)
    client.put("/api/settings", json={"tmdb_key": "k", "tmdb_enabled": True, "write_mode": "file"})
    client.post("/api/lot/analyse", json={"type": "Movie", "engine": "tmdb"})
    _lot_wait(r_lot.LOT_ANALYSE)
    poster = _jpeg()
    fetched = []
    real_get = httpx.get

    def fake_get(url, **kw):
        if "image.tmdb.org" in str(url):
            fetched.append(httpx.URL(url).path)
            return httpx.Response(200, content=poster, request=httpx.Request("GET", url))
        return real_get(url, **kw)
    monkeypatch.setattr(httpx, "get", fake_get)

    # Aperçu : rendu sur l'image réduite (w500), jamais l'originale
    r = client.post("/api/lot/preview", json={"source": {"kind": "tmdb", "ref": "/nu.jpg"}, "style": {"texts": [{"text": "DUNE"}]}})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and fetched == ["/t/p/w500/nu.jpg"]
    assert client.post("/api/lot/preview", json={"source": {"kind": "tpdb", "ref": "12"}}).status_code == 422
    assert client.post("/api/lot/preview", json={"source": {"kind": "fanart", "ref": "https://evil.example/x.jpg"}}).status_code == 400

    target = tmp / "films" / "Dune (2021)" / "poster.jpg"
    target.write_bytes(b"ancienne")
    items = [{"id": "10", "source": {"kind": "tmdb", "ref": "/nu.jpg"}, "style": None}]
    sim = client.post("/api/lot/apply", json={"items": items, "dry_run": True}).json()
    assert sim["dry_run"] and sim["plan"] == [{"name": "Dune", "target": str(target.parent / "poster") + ".*"}]
    assert target.read_bytes() == b"ancienne" and calls["posts"] == []
    # ThePosterDB ne peut pas être posé par le lot
    assert client.post("/api/lot/apply", json={"items": [{"id": "10", "source": {"kind": "tpdb", "ref": "1"}}]}).status_code == 422

    r = client.post("/api/lot/apply", json={"items": items, "dry_run": False}).json()
    assert r == {"dry_run": False, "started": True, "titles": 1}
    st = _lot_wait(r_lot.LOT_JOB)
    assert st["errors"] == [] and st["entries"] == 1
    assert target.read_bytes() == poster and "/t/p/original/nu.jpg" in fetched
    h = client.get("/api/history").json()[0]
    assert h["item_id"] == "10" and h["source"] == "tmdb:/nu.jpg"
    backups = h["detail"]["file"]["backups"]
    assert backups and Path(backups[0]["backup"]).read_bytes() == b"ancienne"  # l'ancienne affiche est sauvegardée
    assert client.get("/api/lot").json()["posted"] == ["10"]
    assert not any(k == "tpdb" for k, _ in seen)


# --- Jellyfin -----------------------------------------------------------------------------------------------
_MAKE_EMBY = deps.make_emby  # l'original, avant le remplacement par la fixture env

def _jellyfin(seen, v13=False):
    """Faux Jellyfin : pas de préfixe /emby, clé dans Authorization, ProductName dans la page publique.
    v13 : comme le Jellyfin 13.0.0 d'un ami de Guillaume (11 décembre 2026) : médiathèques sans ItemId dans
    /Library/VirtualFolders, et /Items à la clé seule qui rend une liste incomplète, sans erreur."""
    full = [{"Id": "m1", "Name": "Film", "Type": "Movie"}, {"Id": "m2", "Name": "Film caché", "Type": "Movie"}]
    def handler(req):
        seen.append((req.method, req.url.path, req.headers.get("authorization"), req.headers.get("x-emby-token")))
        p = req.url.path
        if p == "/System/Info/Public":
            return httpx.Response(200, json={"ServerName": "Jelly", "Version": "10.10.3", "Id": "j1", "ProductName": "Jellyfin Server"})
        if p.startswith("/emby/") or req.headers.get("authorization") != 'MediaBrowser Token="key"':
            return httpx.Response(401)
        if p == "/System/Info":
            return httpx.Response(200, json={"ServerName": "Jelly", "Version": "10.10.3"})
        if p == "/Library/VirtualFolders":
            if v13:
                return httpx.Response(200, json=[{"Name": "Films", "CollectionType": "movies", "Locations": ["/media/films"]}])
            return httpx.Response(200, json=[{"Name": "Films", "CollectionType": "movies", "ItemId": "L1"}])
        if p == "/Library/MediaFolders":
            return httpx.Response(200, json={"Items": [{"Id": "L1", "Name": "Films", "CollectionType": "movies"}], "TotalRecordCount": 1})
        if p == "/Users/u1/Items":
            if req.url.params.get("ParentId") not in (None, "L1"):
                return httpx.Response(200, json={"Items": [], "TotalRecordCount": 0})
            return httpx.Response(200, json={"Items": full, "TotalRecordCount": 2})
        if p == "/Users":
            return httpx.Response(200, json=[{"Id": "u0", "Policy": {"IsAdministrator": False}}, {"Id": "u1", "Policy": {"IsAdministrator": True}}])
        if p == "/Items":  # clé seule : une partie seulement (Jellyfin 13)
            return httpx.Response(200, json={"Items": full[:1], "TotalRecordCount": 1})
        if p.endswith("/Images/Primary") or p.endswith("/Refresh"):
            return httpx.Response(204 if req.method == "POST" else 200, content=b"" if req.method == "POST" else b"img")
        return httpx.Response(404)
    return handler


def test_jellyfin_13_libraries_without_id_and_titles_read_as_admin():
    """Jellyfin 13 : l'identifiant des médiathèques est repris dans /Library/MediaFolders, et les titres sont lus
    au nom de l'administrateur (la clé seule rend une liste incomplète)."""
    seen = []
    j = Emby("http://jf:8096", "key", transport=httpx.MockTransport(_jellyfin(seen, v13=True)), kind="jellyfin")
    assert [(l["Name"], l["ItemId"]) for l in j.libraries()] == [("Films", "L1")]
    assert [i["Id"] for i in j.items("Movie", parent_id="L1")] == ["m1", "m2"]
    assert "/Items" not in [p for m, p, *_ in seen]  # jamais la clé seule avec Jellyfin
    # Emby : la clé seule d'abord, l'administrateur seulement si elle ne donne rien
    seen_e = []
    def emby(req):
        seen_e.append(req.url.path)
        if req.url.path == "/emby/Items":
            return httpx.Response(200, json={"Items": [], "TotalRecordCount": 0})
        if req.url.path == "/emby/Users":
            return httpx.Response(200, json=[{"Id": "a", "Policy": {"IsAdministrator": True}}])
        return httpx.Response(200, json={"Items": [{"Id": "e1", "Type": "Movie"}], "TotalRecordCount": 1})
    e = Emby("http://e:8096", "key", transport=httpx.MockTransport(emby))
    assert [i["Id"] for i in e.items("Movie", parent_id="L")] == ["e1"]
    assert [i["Id"] for i in e.items("Series", parent_id="L")] == ["e1"]
    assert seen_e == ["/emby/Items", "/emby/Users", "/emby/Users/a/Items", "/emby/Users/a/Items"]


def test_jellyfin_13_scan_reads_every_title(env, monkeypatch):
    client, *_ = env
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Emby("http://jf:8096", "key", transport=httpx.MockTransport(_jellyfin([], v13=True)), kind="jellyfin"))
    client.put("/api/settings", json={"server_kind": "jellyfin"})
    r = client.post("/api/scan").json()
    assert r["total"] == 2
    libs = client.get("/api/emby/libraries").json()
    assert [(l["name"], l["managed"], l["counts"]) for l in libs] == [("Films", True, {"Movie": 2})]
    client.put("/api/settings", json={"server_kind": "emby"})  # réglages partagés par les tests suivants


def test_jellyfin_client_paths_and_auth():
    seen = []
    j = Emby("http://jf:8096/", "key", transport=httpx.MockTransport(_jellyfin(seen)), kind="jellyfin")
    assert j.detect() == "jellyfin"
    assert j.ping()["ServerName"] == "Jelly"
    assert [i["Id"] for i in j.items("Movie")] == ["m1", "m2"]  # au nom de l'administrateur
    assert j.get_image("m1")[0] == b"img"
    j.put_image("m1", b"\xff\xd8", "image/jpeg")
    j.refresh("m1")
    for method, path, auth, token in seen:
        assert not path.startswith("/emby") and token is None
        if path != "/System/Info/Public":
            assert auth == 'MediaBrowser Token="key"'
    assert ("POST", "/Items/m1/Images/Primary") in [(m, p) for m, p, *_ in seen]
    # Emby garde son préfixe et son en-tête
    seen_e = []
    def emby(req):
        seen_e.append((req.url.path, req.headers.get("x-emby-token")))
        return httpx.Response(200, json={"ServerName": "E", "Version": "4.8", "Id": "e1"})
    e = Emby("http://e:8096/emby", "key", transport=httpx.MockTransport(emby))
    assert e.detect() == "emby" and e.ping()["ServerName"] == "E"
    assert seen_e[-1] == ("/emby/System/Info", "key")
    # Messages au nom du serveur
    with pytest.raises(ValueError, match="URL de Jellyfin non renseignée"):
        Emby("", "key", kind="jellyfin")
    with pytest.raises(ValueError, match="Clé API d'Emby non renseignée"):
        Emby("http://e", "")


def test_server_kind_setting_and_type_check(env, monkeypatch):
    """Réglages > Serveur : Emby ou Jellyfin ; le test de connexion vérifie le type du serveur."""
    client, *_ = env
    assert client.get("/api/settings").json()["server_kind"] == "emby"
    assert client.put("/api/settings", json={"server_kind": "kodi"}).json()["server_kind"] == "emby"  # inconnu
    assert client.put("/api/settings", json={"server_kind": "jellyfin"}).json()["server_kind"] == "jellyfin"
    assert config.server_name() == "Jellyfin" and config.server_de() == "de Jellyfin"
    made = []
    real = _MAKE_EMBY

    def make(cfg=None):
        cfg = cfg or config.load()
        made.append(cfg["server_kind"])
        return Emby("http://jf:8096", "key", transport=httpx.MockTransport(_jellyfin([])), kind=cfg["server_kind"])
    monkeypatch.setattr(deps, "make_emby", make)
    assert client.post("/api/settings/test?part=emby").json()["emby"] == {"ok": True, "detail": "Jelly 10.10.3"}
    # Jellyfin pris pour un Emby : le test le dit
    client.put("/api/settings", json={"server_kind": "emby"})
    assert client.post("/api/settings/test?part=emby").json()["emby"] == {"ok": False, "detail": "Ce serveur est un Jellyfin, pas un Emby"}
    assert made == ["jellyfin", "emby"]
    # make_emby passe le type choisi au client
    client.put("/api/settings", json={"server_kind": "jellyfin", "emby_url": "http://jf:8096", "emby_key": "k"})
    assert real().kind == "jellyfin" and real().prefix == ""
    client.put("/api/settings", json={"server_kind": "emby"})
    assert real().kind == "emby" and real().prefix == "/emby"


def test_settings_test_checks_type_shown_on_screen(env, monkeypatch):
    """Jellyfin choisi à l'écran mais pas enregistré, sur un Emby : le test vérifie le type affiché (kind)."""
    client, *_ = env

    def emby_srv(req):  # Emby répond aussi sans /emby et accepte l'en-tête de Jellyfin
        p = req.url.path.removeprefix("/emby")
        if p == "/System/Info/Public":
            return httpx.Response(200, json={"ServerName": "GuiguiFlix", "Version": "4.10.2.0", "Id": "e1"})
        return httpx.Response(200, json={"ServerName": "GuiguiFlix", "Version": "4.10.2.0"})

    def make(cfg=None):
        cfg = cfg or config.load()
        return Emby("http://emby:8096", "key", transport=httpx.MockTransport(emby_srv), kind=cfg["server_kind"])
    monkeypatch.setattr(deps, "make_emby", make)
    assert config.load()["server_kind"] == "emby"
    assert client.post("/api/settings/test?part=emby").json()["emby"]["ok"]
    r = client.post("/api/settings/test?part=emby&kind=jellyfin").json()["emby"]
    assert r == {"ok": False, "detail": "Ce serveur est un Emby, pas un Jellyfin"}
    assert config.load()["server_kind"] == "emby"  # le test n'enregistre rien

    # Page publique muette : Jellyfin reconnu par le nom de produit de /System/Info
    def jelly_quiet(req):
        if req.url.path.endswith("/System/Info/Public"):
            return httpx.Response(404)
        return httpx.Response(200, json={"ServerName": "Jelly", "Version": "10.10.3", "ProductName": "Jellyfin Server"})
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Emby("http://jf", "key", transport=httpx.MockTransport(jelly_quiet)))
    r = client.post("/api/settings/test?part=emby&kind=emby").json()["emby"]
    assert r == {"ok": False, "detail": "Ce serveur est un Jellyfin, pas un Emby"}


# --- Plex ---------------------------------------------------------------------------------------------------
def _plex(root, calls):
    """Faux Plex : jeton dans X-Plex-Token, réponses JSON sous MediaContainer, pages par X-Plex-Container-*."""
    film = root / "films" / "Dune (2021)"
    show = root / "series" / "Severance"
    (show / "Season 01").mkdir(parents=True, exist_ok=True)
    film.mkdir(parents=True, exist_ok=True)
    (film / "Dune (2021).mkv").write_bytes(b"v")
    meta = {
        "10": {"ratingKey": "10", "type": "movie", "title": "Dune", "year": 2021, "librarySectionID": 1, "thumb": "/library/metadata/10/thumb/1",
               "summary": " Paul rejoint les Fremen. ", "Guid": [{"id": "imdb://tt1160419"}, {"id": "tmdb://438631"}], "addedAt": 1700000000,
               "Media": [{"videoResolution": "4k", "Part": [{"id": 501, "size": 1000, "file": str(film / "Dune (2021).mkv"), "Stream": [
                   {"streamType": 1, "width": 3840, "height": 1600, "displayTitle": "4K (HEVC Main 10)", "DOVIPresent": True, "colorTrc": "smpte2084"},
                   {"streamType": 2, "displayTitle": "English (TrueHD 7.1)", "extendedDisplayTitle": "English (TrueHD 7.1 Atmos)"}]}]}]},
        "20": {"ratingKey": "20", "type": "show", "title": "Severance", "year": 2022, "librarySectionID": 2,
               "guid": "com.plexapp.agents.thetvdb://371980?lang=fr", "Location": [{"path": str(show)}]},
        "21": {"ratingKey": "21", "type": "season", "title": "Saison 1", "index": 1, "parentRatingKey": "20", "parentTitle": "Severance",
               "librarySectionID": 2, "thumb": "/library/metadata/21/thumb/2"},
        "30": {"ratingKey": "30", "type": "collection", "title": "Dune - Saga", "librarySectionID": 1, "subtype": "movie"},
    }
    lists = {("1", "1"): ["10"], ("2", "2"): ["20"], ("2", "3"): ["21"]}
    episodes = [{"ratingKey": "22", "parentRatingKey": "21", "Media": [{"Part": [{"file": str(show / "Season 01" / "S01E01.mkv")}]}]}]

    def mc(**kw):
        return httpx.Response(200, json={"MediaContainer": kw})

    def handler(req):
        p, q = req.url.path, req.url.params
        calls.setdefault("seen", []).append((req.method, p))
        if p == "/identity":
            return mc(machineIdentifier="abc", version="1.41")
        if req.headers.get("x-plex-token") != "tok":
            return httpx.Response(401)
        if p == "/":
            return mc(friendlyName="PlexDeGuigui", version="1.41.3")
        if p == "/library/sections":
            return mc(Directory=[{"key": "1", "type": "movie", "title": "Films"}, {"key": "2", "type": "show", "title": "Séries"},
                                 {"key": "3", "type": "artist", "title": "Musique"}])
        m = re.fullmatch(r"/library/sections/(\d)/all", p)
        if m and req.method == "GET":
            start, size = int(q.get("X-Plex-Container-Start", 0)), int(q.get("X-Plex-Container-Size", 50))
            if q.get("type") == "4":
                rows = episodes if m.group(1) == "2" else []
            else:
                rows = [{k: copy.deepcopy(v) for k, v in meta[i].items() if k not in ("Location", "Media") or meta[i]["type"] == "movie"}
                        for i in lists.get((m.group(1), q.get("type")), [])]
                for r in rows:  # la liste n'a pas les flux
                    for md in r.get("Media") or []:
                        md["Part"] = [{k: v for k, v in pt.items() if k != "Stream"} for pt in md["Part"]]
            return mc(Metadata=rows[start:start + size], totalSize=len(rows), size=len(rows[start:start + size]))
        if m and req.method == "PUT":
            calls.setdefault("locks", []).append(dict(q))
            return httpx.Response(200)
        m = re.fullmatch(r"/library/sections/(\d)/collections", p)
        if m:
            rows = [meta["30"]] if m.group(1) == "1" else []
            return mc(Metadata=rows, totalSize=len(rows), size=len(rows))
        m = re.fullmatch(r"/library/metadata/(\d+)", p)
        if m:
            return mc(Metadata=[meta[m.group(1)]])
        m = re.fullmatch(r"/library/metadata/(\d+)/posters", p)
        if m and req.method == "POST":
            calls.setdefault("posts", []).append((m.group(1), req.headers.get("content-type"), req.content))
            meta[m.group(1)]["thumb"] = f"/library/metadata/{m.group(1)}/thumb/9"
            return httpx.Response(200)
        if m:
            return mc(Metadata=[{"ratingKey": "metadata://posters/tmdb", "selected": True},
                                {"ratingKey": "upload://posters/abc", "selected": False}])
        if re.fullmatch(r"/library/metadata/\d+/poster", p) and req.method == "PUT":
            calls.setdefault("selected", []).append(q.get("url"))
            return httpx.Response(200)
        if p.endswith("/refresh") and req.method == "PUT":
            calls.setdefault("refresh", []).append(p)
            return httpx.Response(200)
        if p.startswith("/library/metadata/") and "/thumb/" in p or p == "/photo/:/transcode":
            calls.setdefault("thumbs", []).append((p, dict(q)))
            return httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"})
        return httpx.Response(404)
    return handler


def test_plex_client_reads_like_emby(tmp_path):
    from app.plex import Plex
    calls = {}
    px = Plex("http://plex:32400/", "tok", transport=httpx.MockTransport(_plex(tmp_path, calls)))
    assert px.detect() == "plex" and px.ping()["ServerName"] == "PlexDeGuigui"
    libs = px.libraries()
    assert [(l["Name"], l["CollectionType"]) for l in libs] == [("Films", "movies"), ("Séries", "tvshows"), ("Musique", "music")]
    films = list(px.items("Movie,Series,Season,BoxSet", "1", streams=True))
    movie = next(f for f in films if f["Type"] == "Movie")
    assert movie["ProviderIds"] == {"Imdb": "tt1160419", "Tmdb": "438631"} and movie["Path"].endswith("Dune (2021).mkv")
    assert catalog._quality(movie) == ["4K"] and movie["_qkey"] == "501:1000"  # la liste seule : 4K
    assert ("GET", "/library/metadata/10") not in calls["seen"]  # aucune requête par film au scan
    assert catalog._quality({"Type": "Movie", "MediaStreams": px.streams_of("10")}) == ["4K", "HDR", "DV", "ATMOS"]  # fiche du film
    assert px.overview("10") == "Paul rejoint les Fremen." and px.overview("20") == ""  # résumé de la fiche (retour du 2 janvier 2027)
    assert [f["Type"] for f in films] == ["Movie", "BoxSet"]  # la collection reste dans sa médiathèque
    shows = list(px.items("Movie,Series,Season,BoxSet", "2"))
    series, season = shows
    assert series["ProviderIds"] == {"Tvdb": "371980"} and series["Path"].endswith("Severance")  # ancien agent
    assert season["SeriesId"] == "20" and season["IndexNumber"] == 1 and season["Path"].endswith("Season 01")
    assert list(px.items("Movie", "3")) == []  # musique : rien
    img, ctype = px.get_image("10", "Primary", 200)
    assert ctype == "image/jpeg" and calls["thumbs"][-1][0] == "/photo/:/transcode" and calls["thumbs"][-1][1]["width"] == "200"
    px.put_image("10", b"\xff\xd8", "image/jpeg")
    assert calls["posts"][-1] == ("10", "image/jpeg", b"\xff\xd8")  # l'image telle quelle, pas en base64
    assert calls["selected"] == ["upload://posters/abc"]  # l'affiche envoyée est choisie
    px.lock_poster("21", True)
    assert calls["locks"][-1] == {"type": "3", "id": "21", "thumb.locked": "1"}
    px.refresh("10")
    assert calls["refresh"] == ["/library/metadata/10/refresh"]
    with pytest.raises(ValueError, match="Jeton de Plex non renseigné"):
        Plex("http://plex:32400", "")


def test_plex_scan_write_lock_and_restore(env, monkeypatch, tmp_path):
    """Plex de bout en bout : scan, affiche en fichier (noms de Plex) et par l'API avec verrou, retour à l'origine."""
    from app.plex import Plex
    client, *_ = env
    calls = {}
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Plex("http://plex:32400", "tok", transport=httpx.MockTransport(_plex(tmp_path / "px", calls))))
    client.put("/api/settings", json={"server_kind": "plex", "plex_lock": True, "write_mode": "both"})
    r = client.post("/api/scan").json()
    assert r["counts"] == {"Movie": 1, "BoxSet": 1, "Series": 1, "Season": 1}
    season = client.get("/api/items/21").json()
    assert season["library"] == "Séries" and season["target"]["file"] == "Season01.jpg" and season["target"]["dir"].endswith("Season 01")
    coll = client.get("/api/items/30").json()
    assert coll["library"] == "Films"
    # Simulation : le chemin d'envoi de Plex et le verrou
    sim = client.post("/api/apply", json={"item_id": "21", "source": {"kind": "emby", "ref": "21"}, "style": None, "dry_run": True}).json()
    assert sim["plan"]["api"].startswith("POST /library/metadata/21/posters") and sim["plan"]["lock"] is True
    done = client.post("/api/apply", json={"item_id": "21", "source": {"kind": "emby", "ref": "21"}, "style": None, "dry_run": False}).json()
    assert (tmp_path / "px" / "series" / "Severance" / "Season 01" / "Season01.jpg").exists()
    assert [p[0] for p in calls["posts"]] == ["21"]
    assert calls["locks"][-1] == {"type": "3", "id": "21", "thumb.locked": "1"}
    assert client.get("/api/history").json()[0]["detail"]["locked"] is True
    client.post(f"/api/history/{done['history_id']}/restore")
    assert calls["locks"][-1] == {"type": "3", "id": "21", "thumb.locked": "0"}  # verrou levé au retour
    assert not (tmp_path / "px" / "series" / "Severance" / "Season 01" / "Season01.jpg").exists()


def test_plex_quality_read_when_a_film_is_opened(env, monkeypatch, tmp_path):
    """Plex : le scan ne lit que les listes (4K) ; HDR, Dolby Vision et Atmos sont lus à l'ouverture du film,
    une fois, gardés aux scans suivants et relus seulement si ses fichiers changent."""
    from app.plex import Plex
    client, *_ = env
    calls = {}
    handler = _plex(tmp_path / "px", calls)
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Plex("http://plex:32400", "tok", transport=httpx.MockTransport(handler)))
    client.put("/api/settings", json={"server_kind": "plex"})
    fiche = ("GET", "/library/metadata/10")
    client.post("/api/scan")
    assert fiche not in calls["seen"]
    assert next(i for i in client.get("/api/items").json()["items"] if i["id"] == "10")["quality"] == "4K"
    assert client.get("/api/items/10").json()["quality"] == "4K,HDR,DV,ATMOS"
    assert calls["seen"].count(fiche) == 1
    client.get("/api/items/10")
    client.post("/api/scan")
    assert calls["seen"].count(fiche) == 1  # gardée : ni relue à l'ouverture, ni perdue au scan
    assert client.get("/api/items/10").json()["quality"] == "4K,HDR,DV,ATMOS" and calls["seen"].count(fiche) == 1
    # Fichier remplacé (autre taille) : la qualité de la liste revient, puis la fiche est relue à l'ouverture.
    import app.plex as plexmod
    monkeypatch.setattr(plexmod, "_qkey", lambda meta: "501:2000")
    client.post("/api/scan")
    assert next(i for i in client.get("/api/items").json()["items"] if i["id"] == "10")["quality"] == "4K"
    assert client.get("/api/items/10").json()["quality"] == "4K,HDR,DV,ATMOS" and calls["seen"].count(fiche) == 2


def test_plex_lot_reads_quality_only_for_badges(env, monkeypatch, tmp_path):
    """Lot avec Plex : la fiche de chaque film n'est lue que si le modèle choisi pose des badges."""
    from app.plex import Plex
    client, *_ = env
    calls = {}
    handler = _plex(tmp_path / "px", calls)
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Plex("http://plex:32400", "tok", transport=httpx.MockTransport(handler)))
    client.put("/api/settings", json={"server_kind": "plex", "tmdb_key": "k", "tmdb_enabled": True})
    client.post("/api/scan")
    _lot_servers(monkeypatch, [])
    fiche = ("GET", "/library/metadata/10")
    client.post("/api/lot/analyse", json={"type": "Movie", "engine": "tmdb", "status": "all"})
    _lot_wait(r_lot.LOT_ANALYSE)
    assert client.get("/api/lot").json()["rows"][0]["quality"] == "4K" and fiche not in calls["seen"]
    client.post("/api/lot/analyse", json={"type": "Movie", "engine": "tmdb", "status": "all", "badges": True})
    _lot_wait(r_lot.LOT_ANALYSE)
    assert client.get("/api/lot").json()["rows"][0]["quality"] == "4K,HDR,DV,ATMOS" and calls["seen"].count(fiche) == 1


def test_plex_type_checked_at_connection_test(env, monkeypatch, tmp_path):
    from app.plex import Plex
    client, *_ = env
    plex_srv = _plex(tmp_path, {})
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Emby("http://plex:32400", "tok", transport=httpx.MockTransport(plex_srv), kind=(cfg or config.load())["server_kind"]))
    assert client.post("/api/settings/test?part=emby&kind=emby").json()["emby"] == {"ok": False, "detail": "Ce serveur est un Plex, pas un Emby"}
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Plex("http://jf:8096", "tok", transport=httpx.MockTransport(_jellyfin([]))))
    assert client.post("/api/settings/test?part=emby&kind=plex").json()["emby"] == {"ok": False, "detail": "Ce serveur est un Jellyfin, pas un Plex"}
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Plex("http://plex:32400", "tok", transport=httpx.MockTransport(plex_srv)))
    assert client.post("/api/settings/test?part=emby&kind=plex").json()["emby"] == {"ok": True, "detail": "PlexDeGuigui 1.41.3"}


def test_badges_wanted_rule():
    """Même règle que qualityBadges dans app.js : badges cochés seulement, Dolby Vision remplace HDR."""
    from app import badges
    on = {"show_4k": True, "show_hdr": True, "show_dv": True, "show_atmos": True}
    assert badges.wanted("4K,HDR,DV,ATMOS", on) == ["4K", "DV", "ATMOS"]
    assert badges.wanted("4K,HDR", on) == ["4K", "HDR"]
    assert badges.wanted("4K,HDR,DV", {**on, "show_dv": False}) == ["4K", "HDR"]
    assert badges.wanted("ATMOS,4K", {**on, "show_atmos": False}) == ["4K"]
    assert badges.labels(["4K", "DV"]) == "4K · Dolby Vision" and badges.labels([]) == "aucun badge"


def _wait_badges(client):
    import time
    for _ in range(100):
        s = client.get("/api/badges").json()
        if not s["state"]["running"]:
            return s
        time.sleep(0.05)
    raise AssertionError("tâche toujours en cours")


def test_badges_to_redo_after_quality_change(env, monkeypatch):
    """Un film passé en 4K après la pose de son affiche : signalé au scan, refait à l'identique d'un clic, depuis la
    copie de l'image d'origine (l'import d'origine a disparu), avec les nouveaux badges."""
    from app import badges, notify
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    (imp / "Dune (2021).jpg").write_bytes(_jpeg())
    client.post("/api/import/rescan")
    on = {"enabled": True, "show_4k": True, "show_hdr": True, "show_dv": True, "show_atmos": True, "items": []}
    style = {"frame": {"enabled": False}, "gradient": {"enabled": False}, "texts": [], "badges": on}
    r = client.post("/api/apply", json={"item_id": "10", "source": {"kind": "import", "ref": "Dune (2021).jpg"},
                                        "style": style, "dry_run": False}).json()
    h = db.get_history(r["history_id"])
    assert h["detail"]["badges"] == [] and h["detail"]["style"]["badges"]["enabled"] is True
    copy_file = badges.copy_path("10")
    assert copy_file.is_file() and Image.open(copy_file).size == (1000, 1500)
    assert client.get("/api/items?status=all&badges=true").json()["total"] == 0

    # Le film passe en 4K Dolby Vision ; l'image importée n'est plus là.
    (imp / "Dune (2021).jpg").unlink()
    calls["items"]["L1"][0]["MediaStreams"] = [
        {"Type": "Video", "Width": 3840, "Height": 2160, "VideoRange": "HDR", "DisplayTitle": "4K Dolby Vision"}]
    assert client.post("/api/scan").json()["badges_new"] == 1
    lst = client.get("/api/items?status=all&badges=true").json()
    assert lst["total"] == 1 and lst["counts"]["badges"] == 1 and lst["items"][0]["badges_redo"] is True
    d = client.get("/api/items/10").json()["badges_redo"]
    assert (d["written"], d["wanted"], d["redo"]) == ([], ["4K", "DV"], True)
    assert client.post("/api/scan").json()["badges_new"] == 0  # déjà signalé : pas de seconde notification

    sim = client.post("/api/badges/redo", json={"dry_run": True}).json()
    assert sim["dry_run"] and sim["plan"][0]["wanted"] == "4K · Dolby Vision" and sim["plan"][0]["written"] == "aucun badge"
    assert len(db.all_history()) == 1  # simulation : rien d'écrit
    mtime = copy_file.stat().st_mtime_ns
    posts = len(calls["posts"])
    assert client.post("/api/badges/redo", json={}).json()["started"]
    s = _wait_badges(client)
    assert s["state"]["errors"] == [] and s["redo"] == [] and s["manual"] == []
    h2 = db.all_history()[-1]
    assert h2["source"] == "import:Dune (2021).jpg" and h2["mode"] == h["mode"] and h2["detail"]["badges"] == ["4K", "DV"]
    assert len(calls["posts"]) == posts + 1 and h2["detail"]["file"]["backups"]  # affiche d'avant sauvegardée
    assert copy_file.stat().st_mtime_ns == mtime  # la copie n'est pas réencodée
    assert client.get("/api/items/10").json()["badges_redo"] is None

    # Annulée : plus de suivi, la copie est retirée.
    client.post(f"/api/history/{h2['id']}/restore")
    assert not copy_file.exists()

    # Notification après un scan automatique (case des Réglages).
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, title, body: sent.append((title, body)))
    notify.badges_redo(config.load(), [{"display": "Dune"}])
    assert sent and "1 affiche aux badges à refaire" in sent[0][0] and "• Dune" in sent[0][1]
    client.put("/api/settings", json={"notify_badges": False})
    notify.badges_redo(config.load(), [{"display": "Dune"}])
    assert len(sent) == 1


def test_badges_legacy_posters_take_first_scan_as_reference(env, monkeypatch):
    """Affiche posée avant le suivi des badges (ni style ni badges notés) : la qualité du premier scan sert de
    référence ; un changement la signale, à refaire à la main."""
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    (imp / "Dune (2021).jpg").write_bytes(_jpeg())
    client.post("/api/import/rescan")
    style = {"texts": [], "badges": {"enabled": True, "show_4k": True, "items": []}}
    r = client.post("/api/apply", json={"item_id": "10", "source": {"kind": "import", "ref": "Dune (2021).jpg"},
                                        "style": style, "dry_run": False}).json()
    h = db.get_history(r["history_id"])
    old = {k: v for k, v in h["detail"].items() if k not in ("badges", "style", "source_copy")}
    db.set_history_detail(h["id"], old)  # comme une entrée d'une version précédente
    assert client.post("/api/scan").json()["badges_new"] == 0
    assert db.get_history(h["id"])["detail"]["badges_ref"] == ""
    calls["items"]["L1"][0]["MediaStreams"] = [{"Type": "Audio", "DisplayTitle": "TrueHD Atmos 7.1"}]
    assert client.post("/api/scan").json()["badges_new"] == 1
    b = client.get("/api/badges").json()
    assert b["redo"] == [] and [(m["display"], m["was"], m["now"]) for m in b["manual"]] == [("Dune", [], ["ATMOS"])]
    assert client.post("/api/badges/redo", json={"ids": ["10"]}).status_code == 400  # à refaire à la main


def test_plex_badges_quality_reread_at_scan_for_tracked_films(env, monkeypatch, tmp_path):
    """Plex : la liste ne donne que la 4K. Pour un film dont l'affiche porte des badges, le scan relit sa fiche quand
    ses fichiers changent (une requête), pour ne pas le signaler à tort ; les autres films ne sont pas relus."""
    import app.plex as plexmod
    from app import badges
    from app.plex import Plex
    client, tmp, imp, _ = env
    _fresh_data(client, tmp, imp, monkeypatch)
    calls = {}
    handler = _plex(tmp_path / "px", calls)
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: Plex("http://plex:32400", "tok", transport=httpx.MockTransport(handler)))
    client.put("/api/settings", json={"server_kind": "plex"})
    fiche = ("GET", "/library/metadata/10")
    client.post("/api/scan")
    client.get("/api/items/10")  # fiche lue à l'ouverture : 4K, HDR, DV, Atmos
    on = {"enabled": True, "show_4k": True, "show_hdr": True, "show_dv": True, "show_atmos": True}
    db.add_history("10", "Dune", "tmdb:/a.jpg", "api", {"retouches": ["badges"], "badges": ["4K", "DV", "ATMOS"],
                                                         "style": {"badges": on}, "source_copy": "10.jpg"})
    monkeypatch.setattr(plexmod, "_qkey", lambda meta: "501:2000")  # fichier remplacé
    n = calls["seen"].count(fiche)
    assert client.post("/api/scan").json()["badges_new"] == 0
    assert calls["seen"].count(fiche) == n + 1 and badges.state(catalog._by_id()) == {}
    client.post("/api/scan")
    assert calls["seen"].count(fiche) == n + 1  # gardée tant que les fichiers ne changent pas


def _pattern(seed: int) -> bytes:
    """Affiche de test aux blocs pris au hasard (graine) : deux graines donnent deux images bien différentes."""
    import random
    rnd = random.Random(seed)
    im = Image.new("RGB", (600, 900), (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = rnd.randrange(600), rnd.randrange(900)
        d.rectangle((x, y, x + rnd.randrange(40, 200), y + rnd.randrange(40, 300)),
                    fill=(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


def test_repose_posters_replaced_by_the_server(env, monkeypatch):
    """« À reposer » : au scan, une étiquette d'image changée fait comparer l'image du serveur à celle de Postero ;
    une autre image signale le titre. Reposer renvoie l'affiche telle qu'elle était écrite ; « Garder » le retire."""
    from app import repose
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    ours, other = _pattern(1), _pattern(2)
    assert repose.distance(ours, other) > repose.LIMIT
    shown = {"img": None, "asked": 0}
    real = Emby.get_image

    def get_image(self, item_id, kind="Primary", max_width=None):
        if shown["img"] is not None and item_id == "10" and max_width == 200:
            shown["asked"] += 1
            return shown["img"], "image/jpeg"
        return real(self, item_id, kind, max_width)
    monkeypatch.setattr(Emby, "get_image", get_image)
    movie = calls["items"]["L1"][0]

    (imp / "Dune (2021).jpg").write_bytes(ours)
    client.post("/api/import/rescan")
    src = {"kind": "import", "ref": "Dune (2021).jpg"}
    r = client.post("/api/apply", json={"item_id": "10", "source": src, "style": None, "dry_run": False}).json()
    assert repose.copy_file("10").read_bytes() == ours
    assert db.watches()["10"]["state"] == "wait" and db.watches()["10"]["tag_before"] == "t"

    # Le serveur n'a pas encore changé d'image : rien à comparer, aucune requête.
    assert client.post("/api/scan").json()["repose_new"] == [] and shown["asked"] == 0
    # Il montre l'affiche de Postero (nouvelle étiquette) : suivie, sans signal.
    movie["ImageTags"], shown["img"] = {"Primary": "t2"}, ours
    assert client.post("/api/scan").json()["repose_new"] == [] and db.watches()["10"]["state"] == "ok"
    assert shown["asked"] == 1
    client.post("/api/scan")
    assert shown["asked"] == 1  # étiquette inchangée : pas de nouvelle requête

    # Il la remplace par une autre : « À reposer », une seule fois.
    movie["ImageTags"], shown["img"] = {"Primary": "t3"}, other
    assert [x["id"] for x in client.post("/api/scan").json()["repose_new"]] == ["10"]
    movie["ImageTags"] = {"Primary": "t4"}
    assert client.post("/api/scan").json()["repose_new"] == []  # toujours signalé, pas de nouveau
    lst = client.get("/api/items?status=all&repose=true").json()
    assert lst["counts"]["repose"] == 1 and [i["id"] for i in lst["items"]] == ["10"]
    d = client.get("/api/items/10").json()["repose"]
    assert d["redo"] is True and d["since"] > 0 and d["hid"] == r["history_id"]
    assert [x["id"] for x in client.get("/api/repose").json()["redo"]] == ["10"]

    # Simulation, puis Reposer depuis la fiche : même image, même mode, au journal avec la source d'origine.
    sim = client.post("/api/repose", json={"dry_run": True}).json()
    assert sim["dry_run"] and sim["titles"] == 1 and sim["plan"][0]["target"].endswith("poster.*")
    posts = len(calls["posts"])
    done = client.post("/api/repose", json={"ids": ["10"], "dry_run": False}).json()
    assert done["detail"]["reposed"] is True and done["detail"]["retouches"] == []
    assert (tmp / "films" / "Dune (2021)" / "poster.jpg").read_bytes() == ours
    assert base64.b64decode(calls["posts"][posts][2]) == ours
    h = client.get("/api/history").json()[0]
    assert h["source"] == "import:Dune (2021).jpg" and h["id"] == done["history_id"]
    assert db.watches()["10"]["state"] == "wait" and db.watches()["10"]["tag_before"] == "t4"
    assert client.get("/api/items?status=all&repose=true").json()["counts"]["repose"] == 0

    # Remplacée de nouveau : « Garder celle d'Emby » la retire du filtre jusqu'à la prochaine pose.
    movie["ImageTags"], shown["img"] = {"Primary": "t5"}, other
    client.post("/api/scan")
    assert client.get("/api/items/10").json()["repose"] is not None
    assert client.post("/api/items/10/repose/keep").json()["ok"]
    assert client.get("/api/items/10").json()["repose"] is None
    movie["ImageTags"] = {"Primary": "t6"}
    assert client.post("/api/scan").json()["repose_new"] == []
    assert client.post("/api/items/10/repose/keep").status_code == 400
    assert client.post("/api/repose", json={"ids": ["10"]}).status_code == 400

    # Annulée depuis le journal : plus suivie, copie retirée.
    client.post(f"/api/history/{done['history_id']}/restore")
    client.post(f"/api/history/{r['history_id']}/restore")
    assert "10" not in db.watches() and repose.copy_file("10") is None


def test_repose_legacy_posters_use_the_written_file(env, monkeypatch):
    """Affiche posée avant le suivi : l'image du premier scan sert de référence ; une fois remplacée, elle se
    repose avec le fichier écrit s'il est encore celui de Postero, sinon à la main."""
    from app import repose
    client, tmp, imp, calls = env
    _fresh_data(client, tmp, imp, monkeypatch)
    client.post("/api/scan")
    ours, other = _pattern(3), _pattern(4)
    (imp / "Dune (2021).jpg").write_bytes(ours)
    client.post("/api/import/rescan")
    r = client.post("/api/apply", json={"item_id": "10", "source": {"kind": "import", "ref": "Dune (2021).jpg"},
                                        "style": None, "dry_run": False, "mode": "file"}).json()
    # Comme avant cette version : ni copie, ni suivi.
    import shutil
    shutil.rmtree(repose.copy_dir("10"))
    db.watch_delete("10")
    client.post("/api/scan")
    assert db.watches()["10"]["state"] == "ok" and db.watches()["10"]["hid"] == r["history_id"]

    real = Emby.get_image
    monkeypatch.setattr(Emby, "get_image", lambda self, i, kind="Primary", max_width=None:
                        (other, "image/jpeg") if i == "10" and max_width == 200 else real(self, i, kind, max_width))
    calls["items"]["L1"][0]["ImageTags"] = {"Primary": "new"}
    assert [x["id"] for x in client.post("/api/scan").json()["repose_new"]] == ["10"]
    assert client.get("/api/repose").json()["redo"][0]["id"] == "10"
    target = tmp / "films" / "Dune (2021)" / "poster.jpg"
    assert target.read_bytes() == ours
    done = client.post("/api/repose", json={"ids": ["10"], "dry_run": False}).json()
    assert done["detail"]["reposed"] and target.read_bytes() == ours

    # Le fichier écrit n'est plus celui de Postero : à reposer à la main.
    calls["items"]["L1"][0]["ImageTags"] = {"Primary": "newer"}
    client.post("/api/scan")  # « wait » : le serveur montre une autre image, signalé
    shutil.rmtree(repose.copy_dir("10"))
    target.write_bytes(other)
    r = client.post("/api/repose", json={"ids": ["10"], "dry_run": False})
    assert r.status_code == 400 and "posez-la de nouveau" in r.json()["detail"]


def test_home_tiles_and_history_of_one_title(env):
    client, *_ = env
    client.post("/api/scan")
    h = client.get("/api/home").json()
    assert h["types"] == {"Movie": 1, "Series": 1, "Season": 1, "BoxSet": 0}
    # statuts comme la grille : sans les saisons
    assert sum(h["status"].values()) == 2
    assert [x["name"] for x in h["libraries"]] == ["Films", "Séries"]
    assert len(h["months"]) == 12 and len(h["added"]["Movie"]["spark"]) == 12 and len(h["posted"]["spark"]) == 12
    assert h["added"]["Movie"]["spark"][-1] == 1  # titre sans date d'ajout : compté depuis toujours

    db.add_history("10", "Dune", "import:Dune (2021).jpg", "file", {})  # une affiche posée
    h0, h = h, client.get("/api/home").json()
    assert h["status"]["done"] == 1 and h["posted"]["recent"] == h0["posted"]["recent"] + 1
    assert h["posted"]["spark"][-1] == h0["posted"]["spark"][-1] + 1
    # Évolutions au choix par tuile : un compte par jour sur 365 jours, aujourd'hui en dernier
    d0, d = h0["daily"], h["daily"]
    assert all(len(d[k]) == 365 for k in ("Movie", "Series", "episodes", "posted"))
    assert d["posted"][-1] == d0["posted"][-1] + 1 and d["posted_total"] == d0["posted_total"] + 1
    # Épisodes : fichiers des séries, datés de leur fichier ; ceux des films ne comptent pas
    now = time.time()
    with db.conn() as c:
        c.executemany("INSERT INTO media_files(path, item_id, size, mtime) VALUES(?,?,?,?)",
                      [("/s/e1.mkv", "20", 1, now), ("/s/e2.mkv", "20", 1, now - 3 * 86400), ("/s/e0.mkv", "20", 1, now - 400 * 86400),
                       ("/m/f.mkv", "10", 1, now)])
    d = client.get("/api/home").json()["daily"]
    assert d["episodes_total"] == 3 and sum(d["episodes"]) == 2 and d["episodes"][-1] == 1 and d["episodes"][-4] == 1
    assert h["recent"][0]["item_id"] == "10" and h["recent"][0]["name"] == "Dune"
    # journal d'un seul titre (fiche du média)
    assert {r["item_id"] for r in client.get("/api/history?item=10").json()} == {"10"}
    assert client.get("/api/history?item=20").json() == []

    # Taille totale et place récupérable (sans Radarr ni abonnement : taille inconnue, pas de place récupérable)
    assert h["size"]["total"] == 2 and h["rec"] is None and h["layout"] is None
    # Accueil personnalisable : disposition enregistrée, nettoyée (forme d'identifiant, doublons, taille, nom)
    r = client.put("/api/home/layout", json={"groups": [
        {"name": "  Mes   chiffres ", "tiles": [{"id": "movies", "size": "l", "days": 30}, {"id": "filter:3"}, {"id": "movies"}, {"id": "Bad id!"}]},
        {"name": "", "tiles": [{"id": "ring:res", "size": "x", "days": 12}, {"id": "series", "days": 7}, {"id": "boxsets", "w": 3}, {"id": "new", "w": 5}]}]})
    # période gardée si c'est 30, 90 ou 365 jours ; 7 jours (le défaut) ou une valeur inconnue : rien
    want = {"groups": [{"name": "Mes chiffres", "tiles": [{"id": "movies", "size": "l", "days": 30}, {"id": "filter:3", "size": "n"}]},
                       {"name": "", "tiles": [{"id": "ring:res", "size": "n"}, {"id": "series", "size": "n"}, {"id": "boxsets", "w": 3},
                                              {"id": "new", "size": "n"}]}]}
    assert r.status_code == 200 and r.json()["layout"] == want
    assert client.get("/api/home").json()["layout"] == want
    assert client.put("/api/home/layout", json={"groups": [{"name": "x" * 61}]}).status_code == 422
    assert client.put("/api/home/layout", json={"groups": []}).json()["layout"] == {"groups": []}  # tous les groupes retirés
    assert client.delete("/api/home/layout").json() == {"layout": None}
    assert client.get("/api/home").json()["layout"] is None
    # Disposition enregistrée avant les tuiles du score : le groupe « Qualité » est ajouté une fois, à la fin.
    from app import db as appdb
    appdb.meta_set("home_layout", copy.deepcopy(want))
    appdb.meta_set("home_score_tiles", None)
    got = client.get("/api/home").json()["layout"]
    assert got["groups"][:2] == want["groups"] and got["groups"][2]["name"] == "Qualité"
    assert [t["id"] for t in got["groups"][2]["tiles"]][:2] == ["score:avg", "score:types"]
    assert client.get("/api/home").json()["layout"] == got


def test_home_tabbar(env):
    """Barre du bas : pages connues, sans doublon, 5 au plus, dans l'ordre ; défaut rendu par l'oubli du choix."""
    client, *_ = env
    assert client.get("/api/home").json()["tabbar"] is None
    r = client.put("/api/home/tabbar", json={"pages": ["reco", "home", "nope", "reco", "lib", "stats", "history", "health", "collections"]})
    assert r.status_code == 200 and r.json()["tabbar"] == ["reco", "home", "lib", "stats", "history"]
    assert client.get("/api/home").json()["tabbar"] == ["reco", "home", "lib", "stats", "history"]
    assert client.put("/api/home/tabbar", json={"pages": []}).json()["tabbar"] == []
    assert client.put("/api/home/tabbar", json={"pages": ["x"] * 20}).status_code == 422
    assert client.delete("/api/home/tabbar").json() == {"tabbar": None}
    assert client.get("/api/home").json()["tabbar"] is None


def _fake_arr():
    """Faux Radarr et Sonarr (API v3) et faux TMDB (offres de streaming), avec leur état modifiable."""
    st = {
        "radarr": {"tags": [{"id": 1, "label": "keep"}], "items": [
            {"id": 1, "title": "Dune", "year": 2021, "tmdbId": 438631, "tags": [1], "sizeOnDisk": 1000, "titleSlug": "dune-2021",
             "path": "/m/Dune"},
            {"id": 2, "title": "Autre", "year": 2020, "tmdbId": 999, "tags": [], "sizeOnDisk": 500, "titleSlug": "autre"}],
                   "mfiles": [{"id": 41, "movieId": 1, "relativePath": "Dune (2021).mkv", "size": 1000}]},
        "sonarr": {"tags": [], "items": [
            {"id": 5, "title": "Severance", "year": 2022, "tvdbId": 371980, "tmdbId": 95396, "tags": [],
             "statistics": {"sizeOnDisk": 2000}, "titleSlug": "severance", "path": "/s/Severance",
             "seasons": [{"seasonNumber": 1, "monitored": True, "statistics": {"sizeOnDisk": 1200}},
                         {"seasonNumber": 2, "monitored": True, "statistics": {"sizeOnDisk": 800}}]}],
                   "files": [{"id": 31, "seriesId": 5, "seasonNumber": 1, "size": 1200},
                             {"id": 32, "seriesId": 5, "seasonNumber": 2, "size": 500},
                             {"id": 33, "seriesId": 5, "seasonNumber": 2, "size": 300}],
                   "episodes": [{"id": 101, "seriesId": 5, "seasonNumber": 1, "episodeNumber": 1, "title": "Good News", "episodeFileId": 31, "monitored": True},
                                {"id": 102, "seriesId": 5, "seasonNumber": 2, "episodeNumber": 1, "title": "Hello", "episodeFileId": 32, "monitored": True},
                                {"id": 103, "seriesId": 5, "seasonNumber": 2, "episodeNumber": 2, "title": "Goodbye", "episodeFileId": 33, "monitored": False}]},
        "offers": {"movie/438631": ["Netflix"], "movie/999": [], "tv/95396": ["Apple TV"]},
        "calls": [],
    }

    def handler(kind):
        def h(req: httpx.Request) -> httpx.Response:
            s, path = st[kind], req.url.path
            assert req.headers["X-Api-Key"] == "k-" + kind and "k-" + kind not in str(req.url)  # clé dans l'en-tête
            st["calls"].append((kind, req.method, path))
            if path == "/api/v3/system/status":
                return httpx.Response(200, json={"appName": kind.capitalize(), "version": "7.0"})
            if path == "/api/v3/tag" and req.method == "GET":
                return httpx.Response(200, json=s["tags"])
            if path == "/api/v3/tag":
                t = {"id": max([x["id"] for x in s["tags"]] + [10]) + 1, "label": json.loads(req.content)["label"]}
                s["tags"].append(t)
                return httpx.Response(201, json=t)
            m = re.fullmatch(r"/api/v3/tag/(\d+)", path)
            if m and req.method == "PUT":
                t = next(x for x in s["tags"] if x["id"] == int(m[1]))
                t["label"] = json.loads(req.content)["label"]
                return httpx.Response(202, json=t)
            if m and req.method == "DELETE":
                tid = int(m[1])
                if tid in s.get("busy", []) or any(tid in it["tags"] for it in s["items"]):
                    return httpx.Response(400, json=[{"errorMessage": "in use"}])
                s["tags"] = [x for x in s["tags"] if x["id"] != tid]
                return httpx.Response(200)
            if path in ("/api/v3/movie", "/api/v3/series"):
                return httpx.Response(200, json=s["items"])
            m = re.fullmatch(r"/api/v3/(movie|series)/(\d+)", path)
            if m:
                it = next((x for x in s["items"] if x["id"] == int(m[2])), None)
                if it is None:
                    return httpx.Response(404)
                if req.method == "DELETE":
                    s["items"].remove(it)
                    s.setdefault("deleted", []).append((it["id"], dict(req.url.params)))
                    return httpx.Response(200)
                if req.method == "PUT":
                    it.update(json.loads(req.content))
                return httpx.Response(200, json=it)
            if path == "/api/v3/episodefile":
                return httpx.Response(200, json=[f for f in s["files"] if f["seriesId"] == int(req.url.params["seriesId"])])
            if path == "/api/v3/episodefile/bulk" and req.method == "DELETE":
                ids = json.loads(req.content)["episodeFileIds"]
                s["files"] = [f for f in s["files"] if f["id"] not in ids]
                for e in s.get("episodes", []):  # comme un Sonarr réglé pour ne plus suivre un épisode effacé
                    if e["episodeFileId"] in ids and s.get("unmonitor_deleted"):
                        e["monitored"] = False
                return httpx.Response(200)
            # Fichiers sans le titre (26 décembre 2026) : épisodes, suivi, fichiers de film, recherche
            if path == "/api/v3/episode" and req.method == "GET":
                have = {f["id"] for f in s.get("files", [])}
                return httpx.Response(200, json=[{**e, "hasFile": e["episodeFileId"] in have} for e in s.get("episodes", [])
                                                 if e["seriesId"] == int(req.url.params["seriesId"])])
            if path == "/api/v3/episode/monitor" and req.method == "PUT":
                b = json.loads(req.content)
                for e in s.get("episodes", []):
                    if e["id"] in b["episodeIds"]:
                        e["monitored"] = b["monitored"]
                s.setdefault("monitor", []).append((sorted(b["episodeIds"]), b["monitored"]))
                return httpx.Response(202, json=[])
            if path == "/api/v3/moviefile":
                return httpx.Response(200, json=[f for f in s.get("mfiles", []) if f["movieId"] == int(req.url.params["movieId"])])
            m = re.fullmatch(r"/api/v3/moviefile/(\d+)", path)
            if m and req.method == "DELETE":
                f = next(x for x in s["mfiles"] if x["id"] == int(m[1]))
                s["mfiles"].remove(f)
                next(x for x in s["items"] if x["id"] == f["movieId"])["monitored"] = False  # comme un Radarr réglé ainsi
                return httpx.Response(200)
            if path == "/api/v3/command":
                s.setdefault("commands", []).append(json.loads(req.content))
                return httpx.Response(201, json={})
            if path.endswith("/editor"):
                b = json.loads(req.content)
                if "monitored" in b:
                    for it in s["items"]:
                        if it["id"] in (b.get("movieIds") or b.get("seriesIds")):
                            it["monitored"] = b["monitored"]
                    return httpx.Response(202, json=[])
                ids = b.get("movieIds") or b.get("seriesIds")
                for it in s["items"]:
                    if it["id"] in ids:
                        tags = set(it["tags"])
                        it["tags"] = sorted(tags | set(b["tags"]) if b["applyTags"] == "add" else tags - set(b["tags"]))
                return httpx.Response(202, json=[])
            return httpx.Response(404)
        return h

    def tmdb(req: httpx.Request) -> httpx.Response:
        m = re.match(r"/3/(movie|tv)/(\d+)/watch/providers", req.url.path)
        names = st["offers"].get(f"{m[1]}/{m[2]}", []) if m else []
        return httpx.Response(200, json={"results": {"FR": {"flatrate": [{"provider_name": n} for n in names]}}})

    return st, handler, tmdb


def test_radarr_sonarr_tags_and_platform_tags(env, monkeypatch):
    from app import arr, streaming, tags, tmdb

    client, _tmp, _imp, calls = env
    calls["items"]["L2"][0]["ProviderIds"] = {"Tvdb": "371980"}
    client.post("/api/scan")  # avant Radarr et Sonarr : le scan ne lance pas de synchronisation
    st, handler, tm = _fake_arr()
    monkeypatch.setattr(deps, "make_arr", lambda kind, cfg=None: arr.Arr(
        kind, (cfg or config.load())[kind + "_url"], "k-" + kind, transport=httpx.MockTransport(handler(kind))))
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: tmdb.Tmdb("cle", transport=httpx.MockTransport(tm)))
    config.save({"radarr_url": "http://radarr:7878", "radarr_key": "k-radarr", "sonarr_url": "http://sonarr:8989",
                 "sonarr_key": "k-sonarr", "tmdb_key": "cle", "streaming_tags": {"netflix": "netflix", "apple": "apple", "x": "y"}})
    try:
        s = client.get("/api/settings").json()
        assert s["radarr_key_set"] and "radarr_key" not in s and s["streaming_tags"] == {"netflix": "netflix", "apple": "apple"}
        # Lien de la fiche : http ou https seulement
        # (la clé est retapée : l'adresse change d'hôte, audit SEC-25)
        assert config.save({"sonarr_url": "javascript://x/%0Aalert(1)", "sonarr_key": "k-sonarr"})["sonarr_url"] == ""
        assert config.save({"sonarr_url": "javascript:alert(1)", "sonarr_key": "k-sonarr"})["sonarr_url"].startswith("http://")
        assert config.save({"sonarr_url": "192.168.1.5:8989/", "sonarr_key": "k-sonarr"})["sonarr_url"] == "http://192.168.1.5:8989"  # http:// ajouté
        from app.errors import UserError
        with pytest.raises(UserError, match="retapez"):  # autre hôte sans la clé : refusé, la clé ne part pas
            config.save({"sonarr_url": "http://attaquant:8989"})
        assert config.save({"sonarr_url": "http://192.168.1.5:8989/sonarr"})["sonarr_key"] == "k-sonarr"  # même hôte
        # Test avec les valeurs tapées, pas encore enregistrées ; rien de renseigné : dit tel quel
        config.save({"radarr_url": ""})
        r = client.post("/api/settings/test?part=arr", json={"radarr_url": "radarr:7878", "radarr_key": "", "sonarr_url": "", "sonarr_key": ""}).json()
        assert r["radarr"]["ok"] and r["sonarr"] == {"ok": False, "detail": "Sonarr n'est pas configuré"}
        config.save({"radarr_url": "http://radarr:7878", "sonarr_url": "http://sonarr:8989", "sonarr_key": "k-sonarr"})
        config.save({"sonarr_url": "http://sonarr:8989/"})
        assert config.load()["sonarr_url"] == "http://sonarr:8989"
        r = client.post("/api/settings/test?part=arr").json()
        assert r["radarr"]["ok"] and r["sonarr"]["ok"] and "7.0" in r["radarr"]["detail"]

        state = tags.sync()
        assert state["error"] is None
        # tags de plateforme posés d'après TMDB : Dune sur Netflix, Severance sur Apple TV+ ; l'autre film sans offre
        assert [x["label"] for x in st["radarr"]["tags"]] == ["keep", "netflix"]
        dune = st["radarr"]["items"][0]
        assert len(dune["tags"]) == 2 and st["radarr"]["items"][1]["tags"] == []
        assert st["sonarr"]["items"][0]["tags"] == [st["sonarr"]["tags"][0]["id"]]
        assert {(c["tag"], c["op"]) for c in state["changes"]} == {("netflix", "+"), ("apple", "+")}

        o = client.get("/api/tags").json()
        rows = {t["label"]: t for t in o["tags"]}
        assert rows["netflix"]["auto"] == "Netflix" and rows["keep"]["auto"] is None and rows["keep"]["count"] == 1
        assert o["none"] == {"count": 1, "size": 500} and o["total"]["count"] == 3
        assert [i["id"] for i in client.get("/api/items?status=all&tag=netflix").json()["items"]] == ["10"]
        rows = {i["id"]: i for i in client.get("/api/items").json()["items"]}  # colonnes de la vue Tableau
        assert (rows["10"]["tags"], rows["10"]["platforms"], rows["20"]["platforms"]) == (["keep", "netflix"], ["Netflix"], ["Apple TV+"])
        # sélection : « Tout le filtre » (numéros et tailles), aperçu d'un tag en lot sans rien changer
        d = client.get("/api/items?status=all&ids=1").json()
        assert d["total"] == len(d["ids"]) and "items" not in d and {i for i, _ in d["ids"]} >= {"10", "20"}
        pv = client.post("/api/tags/preview", json={"items": ["10", "20", "x"], "label": "netflix", "add": True}).json()
        assert (pv["change"], pv["same"], pv["missing"], pv["platform"]) == ({"sonarr": 1}, 1, 1, True)
        pv = client.post("/api/tags/preview", json={"items": ["10"], "label": "keep", "add": False}).json()
        assert (pv["change"], pv["same"], pv["platform"]) == ({"radarr": 1}, 0, False)
        assert client.get("/api/items?status=all&tag=__none__").json()["total"] == 0  # « Autre » n'est pas dans Emby
        # plusieurs tags : l'un ou l'autre ; sans (notag, ou l'ancien xtag) : aucun d'eux (seuls les titres de Radarr
        # et Sonarr passent) ; avec et sans se cumulent
        ids = lambda qs: [i["id"] for i in client.get("/api/items?" + qs).json()["items"]]
        assert ids("tag=netflix&tag=apple") == ["10", "20"] and ids("tag=netflix&xtag=true") == ["20"]
        assert ids("tag=keep&tag=apple&xtag=true") == [] and ids("xtag=true") == ["10", "20"]  # xtag seul : sans effet
        assert ids("notag=netflix") == ["20"] and ids("notag=keep&notag=apple") == [] and ids("tag=apple&notag=apple") == []
        assert ids("tag=netflix&tag=apple&notag=netflix") == ["20"]
        assert client.get("/api/items?tag=apple").json()["tag_counts"] == {"keep": 1, "netflix": 1, "apple": 1}
        n = client.get("/api/items/20/neighbors?tag=netflix&xtag=true").json()
        assert n["total"] == 1 and n["prev"] is None
        assert "netflix" in client.get("/api/items?status=all").json()["tags"]
        d = client.get("/api/items/10").json()["arr"]
        assert d["service"] == "radarr" and d["url"] == "http://radarr:7878/movie/dune-2021" and d["tags"] == ["keep", "netflix"]
        assert client.get("/api/home").json()["tags"]["none"]["count"] == 1

        # le scan fait foi : Dune n'est plus sur Netflix → tag retiré ; Netflix retiré à la main de rien d'autre
        st["offers"]["movie/438631"] = []
        db.stream_put("movie:438631:FR", [])
        state = tags.sync()
        assert dune["tags"] == [1] and ("netflix", "-") in {(c["tag"], c["op"]) for c in state["changes"]}
        # TMDB muet pour un titre : son tag n'est pas retiré
        monkeypatch.setattr(streaming, "offers", lambda *a: None)
        st["sonarr"]["items"][0]["tags"] = [st["sonarr"]["tags"][0]["id"]]
        tags.sync()
        assert st["sonarr"]["items"][0]["tags"]

        # à la main : delete sur Severance (créé dans Sonarr), puis retiré ; un titre hors Radarr / Sonarr compté à part
        r = client.post("/api/tags/apply", json={"items": ["20", "21"], "label": "delete", "add": True}).json()
        assert r == {"done": 1, "missing": 1}
        assert "delete" in [x["label"] for x in st["sonarr"]["tags"]]
        assert "delete" in client.get("/api/items/20").json()["arr"]["tags"]
        client.post("/api/tags/apply", json={"items": ["20"], "label": "delete", "add": False})
        assert "delete" not in client.get("/api/items/20").json()["arr"]["tags"]
        assert client.post("/api/tags/apply", json={"items": ["20"], "label": "Pas Bon!", "add": True}).status_code == 400
        assert client.post("/api/tags", json={"label": "a-voir"}).json()["label"] == "a-voir"
        assert "a-voir" in [x["label"] for x in st["radarr"]["tags"]]

        # Page Tags : renommer (ses titres le gardent ; un tag de plateforme suit dans les réglages), supprimer
        config.save({"protected_tags": ["keep"]})
        o = client.put("/api/tags/keep", json={"label": "garder"}).json()
        assert o["label"] == "garder" and "garder" in {t["label"] for t in o["tags"]} and o["protected"] == ["garder"]
        assert client.get("/api/items/10").json()["arr"]["tags"] == ["garder"]
        assert client.put("/api/tags/garder", json={"label": "a-voir"}).status_code == 400  # existe déjà
        assert client.put("/api/tags/inconnu", json={"label": "x"}).status_code == 400
        st["offers"]["movie/438631"] = ["Netflix"]
        client.put("/api/tags/apple", json={"label": "appletv"})
        assert config.load()["streaming_tags"]["apple"] == "appletv"
        o = client.delete("/api/tags/garder").json()
        assert o["removed"] == 1 and "garder" not in {t["label"] for t in o["tags"]}
        assert st["radarr"]["items"][0]["tags"] == [] and "garder" not in [x["label"] for x in st["radarr"]["tags"]]
        assert client.get("/api/items/10").json()["arr"]["tags"] == []
        st["radarr"]["busy"] = [x["id"] for x in st["radarr"]["tags"] if x["label"] == "a-voir"]  # sert à un indexeur
        r = client.delete("/api/tags/a-voir")
        assert r.status_code == 400 and "sert encore ailleurs" in r.json()["detail"]
        # Statistiques : barres par tag (un titre en porte plusieurs), titres de Radarr et Sonarr sans tag
        client.post("/api/tags/apply", json={"items": ["10", "20"], "label": "delete", "add": True})
        b = client.get("/api/stats?by=count").json()["tags"]
        assert [(t["label"], t["count"]) for t in b["tags"]][:1] == [("delete", 2)] and b["none"]["count"] == 0
        assert client.get("/api/stats?kind=Movie&by=count").json()["tags"]["tags"][0]["count"] == 1

        # Journal global : poses, renommages, suppressions notés ; « Annuler » remet les titres comme avant
        j = client.get("/api/journal").json()
        ev = {e["action"] for e in j if e["kind"] == "tags"}
        assert {"platform", "apply", "create", "rename", "delete"} <= ev
        last = next(e for e in j if e["action"] == "apply")
        assert last["detail"]["label"] == "delete" and last["detail"]["counts"] == {"done": 2, "same": 0, "missing": 0}
        assert last["can_undo"] and last["actor"] == "user" and last["detail"]["items"][0][2] == "done"
        assert client.post(f"/api/journal/{last['id'][1:]}/undo").json() == {"ok": True}
        assert client.get("/api/items/10").json()["arr"]["tags"] == []
        assert "delete" not in client.get("/api/items/20").json()["arr"]["tags"]
        assert client.post(f"/api/journal/{last['id'][1:]}/undo").status_code == 400  # déjà annulée
        j = client.get("/api/journal").json()
        assert not next(e for e in j if e["id"] == last["id"])["can_undo"]
        gone = next(e for e in j if e["action"] == "delete" and e["detail"]["label"] == "garder")
        assert gone["detail"]["count"] == 1
        client.post(f"/api/journal/{gone['id'][1:]}/undo")  # tag supprimé : recréé et reposé sur ses titres
        assert client.get("/api/items/10").json()["arr"]["tags"] == ["garder"]
        rn = next(e for e in j if e["action"] == "rename" and e["detail"]["new"] == "appletv")
        client.post(f"/api/journal/{rn['id'][1:]}/undo")
        assert "apple" in [x["label"] for x in st["sonarr"]["tags"]] and config.load()["streaming_tags"]["apple"] == "apple"
        scan = next(e for e in j if e["kind"] == "scan")
        assert scan["actor"] == "user" and scan["detail"]["total"] == 3 and not scan["can_undo"]
        assert client.post("/api/journal/999999/undo").status_code == 400
    finally:
        config.save({"radarr_url": "", "sonarr_url": "", "streaming_tags": {}, "protected_tags": ["keep"]})
        tags.sync()
    assert db.arr_media() == [] and client.get("/api/home").json()["tags"] is None


def test_arr_explique_une_mauvaise_adresse():
    """Page HTML (adresse d'un autre service) ou renvoi vers une page de connexion : un message clair."""
    from app import arr
    from app.errors import UserError
    html = httpx.MockTransport(lambda r: httpx.Response(200, text="<html>Login</html>", headers={"content-type": "text/html"}))
    with pytest.raises(UserError, match="adresse à vérifier"):
        arr.Arr("radarr", "http://x", "k", transport=html).ping()
    moved = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "/login"}) if "/api/" in r.url.path
                                else httpx.Response(200, text="<html>Login</html>"))
    with pytest.raises(UserError, match=r"ne répond pas comme une API \(/login\)"):
        arr.Arr("sonarr", "http://x", "k", transport=moved).ping()
    seen = []

    def proxy(r):  # proxy avec page de connexion sur une autre machine : la clé n'y part pas
        seen.append((r.url.host, r.headers.get("x-api-key")))
        return httpx.Response(302, headers={"location": "https://auth.example.org/login?rd=x"})
    with pytest.raises(UserError, match="renvoie vers auth.example.org/login : proxy"):
        arr.Arr("radarr", "https://movies.example.org", "k", transport=httpx.MockTransport(proxy)).ping()
    assert seen == [("movies.example.org", "k")]


def test_arr_suit_une_redirection_sur_la_meme_machine():
    """http vers https et sous-dossier ajouté par le proxy : suivis, et l'adresse corrigée sert ensuite."""
    from app import arr
    seen = []

    def handler(r):
        seen.append((str(r.url), r.headers.get("x-api-key")))
        if r.url.scheme == "http":
            return httpx.Response(301, headers={"location": str(r.url.copy_with(scheme="https"))})
        if not r.url.path.startswith("/radarr/"):
            return httpx.Response(308, headers={"location": "/radarr" + r.url.path})
        return httpx.Response(200, json={"appName": "Radarr", "version": "6"} if r.url.path.endswith("status") else [])
    a = arr.Arr("radarr", "http://nas.lan", "k", transport=httpx.MockTransport(handler))
    assert a.ping() == {"name": "Radarr", "version": "6"}
    assert seen == [("http://nas.lan/api/v3/system/status", "k"), ("https://nas.lan/api/v3/system/status", "k"),
                    ("https://nas.lan/radarr/api/v3/system/status", "k")]
    assert a.url == "https://nas.lan/radarr" and a.tags() == {} and seen[-1][0] == "https://nas.lan/radarr/api/v3/tag"



def test_connexions_un_service_a_la_fois(env, monkeypatch):
    """Réglages › Connexions : chaque service testé seul avec les valeurs tapées, résultat gardé, « Déconnecter »
    efface adresse et clé ; ThePosterDB n'est jamais interrogé pour un test."""
    import time

    from app import arr, fanart, tmdb
    client, *_ = env
    seen = {}
    db.meta_set("conn_tests", None)  # résultats gardés par les tests d'avant
    config.forget(["radarr_url", "radarr_key", "sonarr_url", "sonarr_key"])

    def make_tmdb(cfg=None):
        seen["tmdb"] = (cfg or config.load())["tmdb_key"]
        return tmdb.Tmdb(seen["tmdb"], transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"images": {}})))
    monkeypatch.setattr(deps, "make_tmdb", make_tmdb)
    monkeypatch.setattr(deps, "make_fanart", lambda cfg=None: fanart.Fanart("f", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"name": "The Matrix"}))))
    client.put("/api/settings", json={"tmdb_key": "", "fanart_key": "", "fanart_enabled": False})
    config.forget(["tmdb_key"])
    # Rien d'enregistré : dit tel quel ; une clé tapée est essayée sans être enregistrée
    assert client.post("/api/settings/test?part=tmdb").json() == {"tmdb": {"ok": False, "detail": "clé à renseigner"}}
    assert client.post("/api/settings/test?part=tmdb", json={"tmdb_key": " tapee "}).json()["tmdb"]["ok"]
    assert seen["tmdb"] == "tapee" and not config.load()["tmdb_key"]
    # Fanart.tv coupé : testé quand même s'il est demandé seul, pas par « Tout tester »
    client.put("/api/settings", json={"fanart_key": "f"})
    assert client.post("/api/settings/test?part=fanart").json()["fanart"] == {"ok": True, "detail": "clé valide"}
    assert "fanart" not in client.post("/api/settings/test").json()
    # Serveur : l'adresse tapée est celle testée
    urls = []
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: urls.append(cfg["emby_url"]) or Emby(
        cfg["emby_url"], "k", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"ServerName": "S", "Version": "1"}))))
    assert client.post("/api/settings/test?part=emby", json={"emby_url": "http://autre:8096/ "}).json()["emby"]["ok"]
    assert urls[-1] == "http://autre:8096"

    c = client.get("/api/connections").json()
    # « Tout tester » est passé en dernier : TMDB sans clé enregistrée y a échoué
    assert c["tmdb"]["last"]["ok"] is False and c["tmdb"]["set"] is False and c["fanart"]["last"]["detail"] == "clé valide"
    assert c["emby"]["last"]["detail"] == "S 1" and "at" in c["emby"]["last"]
    assert c["arr"] == []  # ni Radarr ni Sonarr : aucune ligne
    assert c["tpdb"]["last"] is None and c["tpdb"]["paused"] is None  # testé sur son seul clic
    monkeypatch.setitem(tpdb.PAUSE, "until", time.time() + 600)
    assert client.get("/api/connections").json()["tpdb"]["paused"] > time.time()
    assert "tpdb" not in client.post("/api/settings/test").json()  # jamais testé : une requête de plus au site

    # Déconnecter : adresse et clé effacées, titres du service retirés ; la clé d'environnement ne revient pas
    monkeypatch.setattr(deps, "make_arr", lambda kind, cfg=None: arr.Arr(kind, (cfg or config.load())[kind + "_url"], "k",
                        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"appName": "Radarr", "version": "5"}))))
    config.save({"radarr_url": "http://radarr:7878", "radarr_key": "k"})
    assert client.post("/api/settings/test?part=radarr").json()["radarr"] == {"ok": True, "detail": "Radarr 5"}
    db.arr_replace("radarr", [{"id": 1, "tmdb": 603, "tvdb": None, "title": "M", "year": 1999, "tags": [], "size": 1, "path": "", "slug": "m"}])
    s = client.post("/api/connections/radarr/forget").json()
    assert s["radarr_url"] == "" and s["radarr_key_set"] is False and db.arr_media() == []
    assert client.get("/api/connections").json()["arr"] == []
    monkeypatch.setenv("TMDB_API_KEY", "cle-env")
    config.save({"tmdb_key": "k2"})
    client.post("/api/connections/tmdb/forget")
    assert config.load()["tmdb_key"] == ""
    assert client.post("/api/connections/emby/forget").status_code == 400


def test_analyse_valeurs_lisibles():
    """Règles reprises de MyMediaLibrary : résolution (films recadrés), langues VF / VO / MULTI, HDR, codecs."""
    from app import analysis as a
    assert [a.resolution(*r) for r in ((3840, 1600), (2100, 2100), (1920, 800), (1280, 1024), (1280, 536), (720, 576))] == \
        ["4K", "1080p", "1080p", "720p", "720p", "SD"]
    assert [a.resolution(*r) for r in ((1800, 1080), (1440, 1080), (1920, 768), (960, 720))] == ["1080p", "1080p", "1080p", "720p"]
    assert (a.langs_simple(["fre"]), a.langs_simple(["fra", "eng"]), a.langs_simple(["eng"]), a.langs_simple(["und"])) == \
        ("VF", "MULTI", "VO", None)
    t = a.from_ffprobe({"streams": [
        {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}, "width": 600, "height": 900},
        {"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160, "color_transfer": "smpte2084",
         "side_data_list": [{"side_data_type": "DOVI configuration record"}]},
        {"codec_type": "audio", "codec_name": "truehd", "tags": {"language": "eng"}},
        {"codec_type": "audio", "codec_name": "eac3", "disposition": {"default": 1}, "tags": {"language": "fre"}},
        {"codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "fre"}}], "format": {"duration": "7200.4"}})
    assert (t["res"], t["vcodec"], t["acodec"], t["langs"], t["subs"], t["hdr"], t["duration"]) == \
        ("4K", "H.265", "E-AC3", ["eng", "fre"], ["fre"], "Dolby Vision", 7200)
    assert a.lang_codes(["fre", "FRA", "vff", "eng", "en", "und", "jpn", "", None, "fil"]) == {"fr", "en", "ja", "fil"}
    s = a.from_streams([{"Type": "Video", "Codec": "h264", "Width": 1920, "Height": 1080, "VideoRange": "SDR"},
                        {"Type": "Audio", "Codec": "dts", "Profile": "DTS-HD MA", "Language": "fre"}])
    assert (s["res"], s["vcodec"], s["acodec"], s["langs"], s["hdr"]) == ("1080p", "H.264", "DTS-HD MA", ["fre"], None)


def test_statistiques_et_analyse_des_fichiers(env, monkeypatch):
    """Statistiques : films d'après les flux du serveur sans analyse ; avec l'analyse, chaque fichier vidéo lu une
    fois (relu seulement s'il change), la taille vient des fichiers ; un relevé d'historique par jour."""
    from app import analysis, stats
    client, tmp, imp, calls = env
    calls["items"]["L1"][0]["MediaStreams"] = [
        {"Type": "Video", "Codec": "hevc", "Width": 3840, "Height": 1600},
        {"Type": "Audio", "Codec": "eac3", "Language": "fre"}, {"Type": "Audio", "Codec": "ac3", "Language": "eng"}]
    client.post("/api/scan")
    o = client.get("/api/stats?by=count").json()
    assert o["titles"] == 2 and o["by"] == "count"
    assert _core(o["rings"]["res"]) == [{"key": "4K", "value": 1, "pct": 0.5}, {"key": "?", "value": 1, "pct": 0.5}]
    assert o["rings"]["langs"][0]["key"] == "MULTI" and o["rings"]["library"][0]["value"] == 1
    assert client.get("/api/stats?by=size").json()["by"] == "count"  # aucune taille connue : en nombre
    assert _core(client.get("/api/stats?kind=Series&by=count").json()["rings"]["res"]) == [{"key": "?", "value": 1, "pct": 1.0}]
    assert o["history"] and o["history"][-1]["all"]["n"] == 2  # relevé fait au scan
    # Filtres croisés : les autres graphiques sur les titres filtrés, le graphique filtré garde toutes ses valeurs
    f = client.get('/api/stats?by=count&filters={"res":["4K"]}').json()
    assert (f["titles"], f["all_titles"], f["filters"]) == (1, 2, {"res": ["4K"]})
    assert [r["key"] for r in f["rings"]["res"]] == ["4K", "?"]
    assert _core(f["rings"]["vcodec"]) == [{"key": "H.265", "value": 1, "pct": 1.0}] and f["rings"]["hdr"][0]["key"] == "SDR"
    f = client.get('/api/stats?by=count&filters={"res":["4K","?"],"vcodec":["H.265"],"bad":["x"]}').json()
    assert f["titles"] == 1 and "bad" not in f["filters"] and [r["key"] for r in f["rings"]["vcodec"]] == ["H.265", "?"]
    assert client.get("/api/stats?filters=pas-du-json").json()["titles"] == 2
    assert client.get('/api/stats?by=count&filters={"genre":["Drame-inconnu"]}').json()["titles"] == 0
    # Tuiles (retour du 23/12) : calculées sur les titres retenus (type et filtres) ; titres sans fiche technique listés
    t = o["tiles"]
    assert t["types"] == {"Movie": 1, "Series": 1} and 1 <= t["todo"] <= 2 and t["size"]["total"] == 2, t  # affiches posées : selon les tests d'avant
    assert client.get("/api/stats?kind=Series&by=count").json()["tiles"]["types"] == {"Movie": 0, "Series": 1}
    assert f["tiles"]["types"] == {"Movie": 1, "Series": 0} and f["tiles"]["todo"] <= 1
    assert [x["type"] for x in o["notech"]] == ["Series"] and f["notech"] == []

    # Analyse des fichiers (ffprobe simulé) : le film et deux épisodes de la série
    ep = tmp / "series" / "Severance" / "Season 1"
    (ep / "S01E01.mkv").write_bytes(b"x" * 300)
    (ep / "S01E02.mkv").write_bytes(b"x" * 500)
    (ep / "notes.txt").write_text("pas une vidéo")
    probed = []

    def probe(path):
        probed.append(path)
        if "Severance" not in path:  # le film
            return {"res": "4K", "vcodec": "H.265", "acodec": "E-AC3", "langs": ["fre", "eng"], "subs": ["fre"],
                    "hdr": "Dolby Vision", "atmos": True}
        return {"res": "1080p", "vcodec": "H.264", "acodec": "AAC", "langs": ["eng"], "subs": [], "hdr": None}
    monkeypatch.setattr(analysis, "probe", probe)
    # Progression : d'abord les titres parcourus (recherche des fichiers), puis les fichiers lus
    seen_states, listing = [], analysis.video_files
    monkeypatch.setattr(analysis, "video_files", lambda local: seen_states.append(dict(analysis.STATE)) or listing(local))
    r = analysis.run()
    assert (r["files"], r["probed"], r["missing"]) == (3, 3, 0)
    assert [(x["phase"], x["done"], x["total"]) for x in seen_states] == [("list", 1, 2), ("list", 2, 2)]
    assert (analysis.STATE["phase"], analysis.STATE["done"], analysis.STATE["total"]) == ("probe", 3, 3)
    assert analysis.run()["probed"] == 0 and len(probed) == 3  # inchangés : rien n'est relu
    (ep / "S01E02.mkv").write_bytes(b"x" * 600)
    assert analysis.run()["probed"] == 1
    # « Relire » sur la fiche : les fichiers d'un seul titre, même inchangés (retour du 23/12)
    monkeypatch.setattr(analysis, "available", lambda: True)
    n = len(probed)
    r = client.post("/api/items/20/reanalyse").json()
    assert (r["files"], r["errors"]) == (2, 0) and len(probed) == n + 2 and all("Severance" in p for p in probed[n:])
    assert client.post("/api/items/nope/reanalyse").status_code == 404
    # Film : le dossier est relu (le fichier a pu être remplacé sous un autre nom), sans les bonus ; un fichier parti est oublié
    dune = tmp / "films" / "Dune (2021)"
    (dune / "Dune.2021.2160p.mkv").write_bytes(b"x" * 700)
    (dune / "Dune-sample.mkv").write_bytes(b"x" * 10)
    n = len(probed)
    assert client.post("/api/items/10/reanalyse").json()["files"] == 2
    assert sorted(Path(p).name for p in probed[n:]) == ["Dune (2021).mkv", "Dune.2021.2160p.mkv"]
    (dune / "Dune.2021.2160p.mkv").unlink()
    (dune / "Dune-sample.mkv").unlink()
    assert client.post("/api/items/10/reanalyse").json()["files"] == 1
    assert [Path(f["path"]).name for f in client.get("/api/items/10").json()["media"]["files"]] == ["Dune (2021).mkv"]
    with analysis.LOCK:  # pendant l'analyse de toute la médiathèque : refusé, sans attendre
        assert client.post("/api/items/20/reanalyse").status_code == 400
    o = client.get("/api/stats?kind=Series").json()
    assert (o["by"], o["size"], o["files"]) == ("size", 900, 2)
    # par taille, chaque tranche garde aussi son nombre de titres (retour du 23/12 : voir les deux mesures)
    assert o["rings"]["res"] == [{"key": "1080p", "value": 900, "pct": 1.0, "n": 1, "size": 900}] and o["rings"]["langs"][0]["key"] == "VO"
    # Filtres Fichier de la Médiathèque, d'après les fichiers analysés ;
    # chaque valeur comptée avec les autres filtres ; langues ramenées à un code (« fre » → fr, « eng » → en)
    fc = client.get("/api/items?status=all").json()["file_counts"]
    assert fc["res"] == {"4K": 1, "1080p": 1} and fc["hdr"] == {"Dolby Vision": 1, "SDR": 1}
    assert fc["version"] == {"MULTI": 1, "VO": 1} and fc["vcodec"] == {"H.264": 1, "H.265": 1}
    assert fc["lang"] == {"en": 2, "fr": 1} and fc["sub"] == {"fr": 1, "none": 1, "nofr": 1}
    # Badges des vignettes : résolution, HDR, version, codecs, Atmos (choix dans Affichage)
    by = {i["id"]: i for i in client.get("/api/items?status=all").json()["items"]}
    assert {k: by["10"][k] for k in ("res", "hdr", "version", "vcodec", "acodec", "atmos")} == \
        {"res": "4K", "hdr": "Dolby Vision", "version": "MULTI", "vcodec": "H.265", "acodec": "E-AC3", "atmos": True}
    assert (by["20"]["hdr"], by["20"]["atmos"], by["20"]["over"]) == ("SDR", False, False)
    ids = lambda qs: sorted(i["id"] for i in client.get("/api/items?" + qs).json()["items"])  # noqa: E731
    assert ids("res=4K") == ["10"] and ids("res=4K&res=1080p") == ["10", "20"] and ids("lang=fr") == ["10"]
    assert ids("sub=none") == ["20"] and ids("res=4K&version=VO") == [] and ids("acodec=AAC&lang=en") == ["20"]
    fc = client.get("/api/items?res=4K").json()["file_counts"]
    assert fc["res"] == {"4K": 1, "1080p": 1} and fc["version"] == {"MULTI": 1} and fc["sub"] == {"fr": 1}
    n = client.get("/api/items/10/neighbors?lang=en&vcodec=H.264").json()
    assert (n["total"], n["next"]["id"]) == (2, "20")  # le titre ouvert garde sa place
    assert client.get("/api/items/21/neighbors?type=Season&res=1080p").json()["total"] == 1  # la saison suit sa série
    # Vue Tableau : résolution, taille (fichiers), tags et plateformes de chaque titre de la page ; tri par taille
    d = client.get("/api/items?sort=size").json()
    assert [(i["id"], i["res"], i["size"]) for i in d["items"]] == [("20", "1080p", 900), ("10", "4K", 1)]
    assert d["items"][0]["tags"] is None and d["items"][0]["platforms"] is None  # ni Radarr, ni Sonarr, ni offre lue
    assert [i["id"] for i in client.get("/api/items?sort=alpha").json()["items"]] == ["10", "20"]
    assert client.get("/api/items/10/neighbors?sort=size").json()["prev"]["id"] == "20"
    # Fiche du média : chaque fichier, par saison et épisode ; le résumé de la série et de chaque saison
    m = client.get("/api/items/20").json()["media"]
    assert [(f["season"], f["episode"], f["size"], f["res"]) for f in m["files"]] == [(1, 1, 300, "1080p"), (1, 2, 600, "1080p")]
    assert (m["summary"]["count"], m["summary"]["size"], m["summary"]["version"], m["summary"]["hdr"]) == (2, 900, "VO", "SDR")
    assert [(s["season"], s["files"], s["size"], s["acodec"]) for s in m["seasons"]] == [(1, 2, 900, "AAC")]
    f = client.get("/api/items/10").json()["media"]
    assert f["seasons"] == [] and f["files"][0]["langs"] == ["en", "fr"] and f["summary"]["res_other"] == []
    assert stats.season_episode("/tv/Show/Saison 3/Show - 3x01.mkv") == (3, None)
    assert stats.season_episode("/tv/Show/Specials/Show.S00E04.mkv") == (0, 4)
    assert client.get("/api/items/21").json()["media"] is None  # une saison : la fiche de sa série
    # Liens de la fiche : le serveur multimédia (identifiant lu au scan), Seerr (avec sa clé)
    from app.routes import items as r_items
    db.meta_set("server_id", None)
    config.save({**config.load(), "server_kind": "emby"})
    r_items._SID_TRY["at"] = 0
    ids = {"ids": [{"name": "Emby", "id": "10"}]}  # l'identifiant du titre reste affiché, sans lien
    monkeypatch.setattr(Emby, "server_id", lambda self: None)  # serveur sans identifiant : pas de lien
    assert client.get("/api/items/10").json()["links"] == ids
    monkeypatch.setattr(Emby, "server_id", lambda self: "lu")  # pas encore de scan : lu par la fiche, après 10 min
    assert client.get("/api/items/10").json()["links"] == ids
    r_items._SID_TRY["at"] = 0
    assert "serverId=lu" in client.get("/api/items/10").json()["links"]["server"]["url"] and db.meta_get("server_id") == "lu"
    db.meta_set("server_id", "srv1")
    config.save({**config.load(), "seerr_url": "http://seerr.lan:5055/", "seerr_key": "s"})
    ln = client.get("/api/items/10").json()["links"]
    assert ln["server"]["url"].endswith("/web/index.html#!/item?id=10&serverId=srv1") and ln["server"]["name"] == "Emby"
    assert ln["seerr"] == "http://seerr.lan:5055/movie/438631"
    config.save({**config.load(), "server_kind": "plex"})
    assert "/details?key=%2Flibrary%2Fmetadata%2F10" in client.get("/api/items/10").json()["links"]["server"]["url"]
    config.save({**config.load(), "server_kind": "emby", "seerr_url": "", "seerr_key": ""})
    # Un dossier absent (partage non monté) : ses fichiers déjà lus sont gardés
    monkeypatch.setattr(analysis, "_local", lambda it, cfg: str(tmp / "absent") if it["type"] == "Series" else it["path"])
    assert analysis.run()["missing"] == 1 and stats.overview("Series")["files"] == 2
    snap = stats.snapshot()
    assert {k: v for k, v in snap["Series"].items() if k != "ind"} == {"n": 1, "size": 900, "files": 2, "rec": {"n": 0, "size": 0}}
    ind = snap["Series"]["ind"]  # évolution (carte du 28 décembre 2026) : épisodes lus, taille moyenne d'un épisode
    assert ind["avg"] == {"movie": None, "episode": 450} and ind["known"]["n"] == 1 and ind["missing"] == 0
    assert set(client.get("/api/stats?kind=Series").json()["flows"]) == {"posted", "added"}
    days = [p["day"] for p in db.history_points()]
    assert len(days) == len(set(days))  # un relevé par jour
    db.meta_set("analysis", None)


def test_arr_port_oublie(env, monkeypatch):
    """Adresse sans port qui ne répond pas : le message suggère le port par défaut du service."""
    from app import arr
    client, *_ = env

    def refuse(r):
        raise httpx.ConnectError("refused", request=r)
    monkeypatch.setattr(deps, "make_arr", lambda kind, cfg=None: arr.Arr(kind, (cfg or config.load())[f"{kind}_url"], "k",
                                                                          transport=httpx.MockTransport(refuse)))
    r = client.post("/api/settings/test?part=radarr", json={"radarr_url": "http://192.168.10.34", "radarr_key": "k"}).json()
    assert r["radarr"]["ok"] is False and "port oublié ? (Radarr : 7878" in r["radarr"]["detail"]
    r = client.post("/api/settings/test?part=sonarr", json={"sonarr_url": "http://192.168.10.34:8989", "sonarr_key": "k"}).json()
    assert "port oublié" not in r["sonarr"]["detail"]
    db.meta_set("conn_tests", None)


def test_planning_cron_du_scan(env):
    """Planning cron : prochains passages, expressions refusées, scan dû d'après le dernier passage."""
    import time as t_

    from app import catalog, cron
    base = t_.mktime((2026, 12, 22, 10, 7, 0, 0, 0, -1))  # mardi 22 décembre 2026, 10 h 07 (heure locale)

    def nxt(expr):
        return t_.localtime(cron.next_after(expr, base))[:5]
    assert nxt("0 4 * * *") == (2026, 12, 23, 4, 0)
    assert nxt("*/15 * * * *") == (2026, 12, 22, 10, 15)
    assert nxt("30 2 * * 1") == (2026, 12, 28, 2, 30)  # le lundi suivant
    assert nxt("0 0 1 1 *") == (2027, 1, 1, 0, 0)
    assert nxt("0 12 25 * 0") == (2026, 12, 25, 12, 0)  # le 25 OU le dimanche, comme cron
    assert nxt("0 9 * * 7") == (2026, 12, 27, 9, 0)  # 7 : dimanche aussi
    assert cron.next_after("0 0 31 2 *", base) is None
    assert cron.clean(" 0  4 * * * ") == "0 4 * * *"
    assert cron.clean("60 * * * *") == cron.clean("bonjour") == cron.clean("* * * *") == ""
    client = env[0]
    try:
        assert client.put("/api/settings", json={"scan_cron": "pas un cron"}).json()["scan_cron"] == ""
        s = client.put("/api/settings", json={"scan_cron": "0 4 * * *", "scan_every": 0}).json()
        assert s["scan_cron"] == "0 4 * * *" and t_.localtime(s["scan"]["next"])[3:5] == (4, 0)
        db.meta_set("auto_scan_try", None)
        db.meta_set("last_scan", t_.time())
        assert not catalog.AUTO.due()
        db.meta_set("last_scan", t_.time() - 2 * 86400)  # un passage de 4 h manqué depuis : dû
        assert catalog.AUTO.due()
    finally:
        config.save({"scan_cron": ""})
        db.meta_set("last_scan", None)
    assert not catalog.AUTO.due()


def test_seerr_streaming_et_place_recuperable(env, monkeypatch):
    """Seerr prend le relais de TMDB pour les offres ; page Streaming et place récupérable (abonnements, tags inclus
    et exclus) ; relevé de l'historique."""
    from app import arr, stats, tags, tmdb
    client, _tmp, _imp, calls = env
    calls["items"]["L2"][0]["ProviderIds"] = {"Tvdb": "371980"}
    client.post("/api/scan")
    st, handler, _tm = _fake_arr()
    seen = []

    def seerr(req: httpx.Request) -> httpx.Response:
        assert req.headers["X-Api-Key"] == "k-seerr"
        seen.append(req.url.path)
        if req.url.path == "/api/v1/status":
            return httpx.Response(200, json={"version": "2.7.3", "commitTag": "local"})
        if req.url.path == "/api/v1/auth/me":
            return httpx.Response(200, json={"id": 1})
        m = re.match(r"/api/v1/(movie|tv)/(\d+)$", req.url.path)
        names = st["offers"].get(f"{m[1]}/{m[2]}", []) if m else []
        return httpx.Response(200, json={"id": 1, "watchProviders": [
            {"iso_3166_1": "US", "flatrate": [{"name": "Hulu"}]},
            {"iso_3166_1": "FR", "flatrate": [{"name": n} for n in names]}]})
    monkeypatch.setattr(deps, "make_arr", lambda kind, cfg=None: arr.Arr(
        kind, (cfg or config.load())[kind + "_url"], "k-" + kind, transport=httpx.MockTransport(handler(kind))))
    monkeypatch.setattr(deps, "make_seerr", lambda cfg=None: arr.Seerr(
        (cfg or config.load())["seerr_url"], "k-seerr", transport=httpx.MockTransport(seerr)))
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: tmdb.Tmdb("cle", transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    with db.conn() as c:  # offres gardées par les tests d'avant : relues ici
        c.execute("DELETE FROM streaming_cache")
    config.save({"radarr_url": "http://radarr:7878", "radarr_key": "k-radarr", "sonarr_url": "http://sonarr:8989",
                 "sonarr_key": "k-sonarr", "tmdb_key": "cle", "seerr_url": "seerr:5055", "seerr_key": "k-seerr",
                 "streaming_tags": {"netflix": "netflix", "apple": "apple"}})
    try:
        s = client.get("/api/settings").json()
        assert s["seerr_key_set"] and "seerr_key" not in s and s["seerr_url"] == "http://seerr:5055"
        r = client.post("/api/settings/test?part=seerr").json()["seerr"]
        assert r == {"ok": True, "detail": "Seerr 2.7.3"}
        assert client.get("/api/connections").json()["seerr"]["set"]
        state = tags.sync()  # TMDB en panne : Seerr répond, les tags sont posés quand même
        assert state["error"] is None and {(c["tag"], c["op"]) for c in state["changes"]} == {("netflix", "+"), ("apple", "+")}
        assert "/api/v1/movie/438631" in seen

        # Place récupérable : mes plateformes et sans tag protégé. Dune porte « keep » : sur Netflix, pas récupérable.
        o = client.get("/api/streaming").json()
        sev = client.get("/api/items?status=all&type=Series").json()["size"]  # taille : Radarr / Sonarr, ou les fichiers
        assert o["recoverable"] == {"n": 1, "size": sev} and o["sources"] == ["TMDB", "Seerr"] and "keep" in o["tags"]
        assert stats.snapshot()["all"]["rec"] == {"n": 1, "size": sev}
        assert client.get("/api/home").json()["rec"] == {"n": 1, "size": sev}  # tuile Place récupérable de l'accueil
        # Le même, en filtre prêt de la Médiathèque (« Mes filtres ») : mêmes titres, même taille
        b = client.get("/api/filters").json()["builtin"]
        assert b == [{"id": "rec", "name": "Place récupérable", "query": "status=all&plat=netflix&plat=apple&notag=keep"}]
        d = client.get("/api/items?" + b[0]["query"]).json()
        assert [i["id"] for i in d["items"]] == ["20"] and d["size"] == sev and d["subs"] == ["netflix", "apple"]
        # Il se remplace (enregistré sous son nom) et se supprime comme les autres (retour du 26 décembre 2026)
        fid = client.post("/api/filters", json={"name": "place récupérable", "query": "status=all&plat=netflix"}).json()["id"]
        assert client.get("/api/filters").json()["builtin"] == []
        client.delete(f"/api/filters/{fid}")
        assert client.get("/api/filters").json()["builtin"] == b
        assert client.delete("/api/filters/rec").json() == {"filters": []}
        assert client.get("/api/filters").json()["builtin"] == [] and client.get("/api/home").json()["rec"] == {"n": 1, "size": sev}
        db.meta_set("rec_filter_off", False)  # remis pour la suite (et dans finally)
        # Sans tag protégé, Dune compte ; l'ancien « Inclure » a disparu (les filtres se cumulent)
        config.save({"protected_tags": []})
        assert client.get("/api/streaming").json()["recoverable"]["n"] == 2
        assert client.get("/api/filters").json()["builtin"][0]["query"] == "status=all&plat=netflix&plat=apple"
        db.stream_put("movie:438631:FR", [])  # Dune n'est plus sur Netflix
        assert client.get("/api/streaming").json()["recoverable"]["n"] == 1
        config.save({"streaming_tags": {}})  # aucun abonnement : pas de filtre prêt
        assert client.get("/api/filters").json()["builtin"] == [] and client.get("/api/home").json()["rec"] is None
    finally:
        config.save({"radarr_url": "", "sonarr_url": "", "seerr_url": "", "streaming_tags": {}, "protected_tags": ["keep"]})
        config.forget(["seerr_key"])
        db.meta_set("rec_filter_off", False)
        tags.sync()


def test_seerr_cle_refusee_et_adresse_d_un_autre_service():
    from app import arr
    from app.errors import UserError

    def refuse(req):
        if req.url.path == "/api/v1/status":
            return httpx.Response(200, json={"version": "2.7.3", "commitTag": "x"})
        return httpx.Response(403, json={"message": "no"})
    with pytest.raises(UserError, match="Clé API de Seerr refusée"):
        arr.Seerr("http://s", "k", transport=httpx.MockTransport(refuse)).ping()
    radarr = httpx.MockTransport(lambda r: httpx.Response(200, json={"appName": "Radarr", "version": "7"}))
    with pytest.raises(UserError, match="pas un Seerr"):
        arr.Seerr("http://s", "k", transport=radarr).ping()


def test_filtres_titre_et_gestion(env):
    """« + filtre » : Taille (tranches), Année (décennie), Genre, Note (note du public), Plateforme (offres gardées) ;
    genres et note lus au scan ; une saison suit sa série."""
    from app import db
    client, tmp, imp, calls = env
    calls["items"]["L1"][0].update(Genres=["Science Fiction", "Aventure"], CommunityRating=7.84)
    calls["items"]["L2"][0].update(Genres=["Drame"], CommunityRating=8.7)
    client.post("/api/scan")
    with db.conn() as c:  # base partagée par les tests : ni fichiers ni offres d'un test précédent
        c.execute("DELETE FROM media_files")
        c.execute("DELETE FROM streaming_cache")
    db.file_put("/f/dune.mkv", "10", 30 * 10**9, 0, {"res": "4K"})
    db.stream_put("movie:438631:FR", ["Netflix", "Canal+"])
    fc = client.get("/api/items?status=all").json()["file_counts"]
    assert fc["year"] == {"2020": 2} and fc["note"] == {"8": 1, "7": 1}
    assert fc["genre"] == {"Aventure": 1, "Drame": 1, "Science-Fiction": 1}  # rapprochés sous le nom français (26 décembre 2026)
    assert fc["gb"] == {"20-50": 1, "?": 1} and fc["plat"] == {"netflix": 1, "canal": 1}  # Severance : ni taille, ni offre lue
    assert fc["res"] == {"4K": 1, "?": 1} and "?" not in fc["plat"] and "?" not in fc["year"]  # « Inconnu » des Statistiques
    ids = lambda q: sorted(i["id"] for i in client.get("/api/items?status=all&" + q).json()["items"])  # noqa: E731
    assert ids("genre=Drame") == ["20"] and ids("genre=Drame&genre=Aventure") == ["10", "20"]
    assert ids("note=8") == ["20"] and ids("year=2010") == [] and ids("gb=20-50") == ["10"] and ids("plat=netflix") == ["10"]
    assert ids("type=Season&genre=Drame") == ["21"]
    assert ids("gb=%3F") == ["20"] and ids("res=%3F&res=4K") == ["10", "20"] and ids("plat=%3F") == []
    d = client.get("/api/items?status=all&genre=Drame").json()["file_counts"]
    assert d["genre"]["Aventure"] == 1 and d["note"] == {"8": 1}  # compté avec les autres filtres
    assert client.get("/api/items/20/neighbors?genre=Drame").json()["total"] == 1


def test_detail_analyse_fichier(env):
    """Détail de l'analyse d'un fichier (maquette A du 25 décembre 2026) : valeurs brutes, pistes, ce que dit le nom ;
    ce que voit le serveur multimédia quand il voit autre chose ; un fichier qui n'est pas au titre : 404."""
    import json
    from app import db
    client, tmp, imp, calls = env
    client.post("/api/scan")
    with db.conn() as c:
        c.execute("DELETE FROM media_files")
        c.execute("UPDATE items SET tech=? WHERE id='10'", (json.dumps({"res": "720p", "w": 1280, "h": 720, "vcodec": "H.265",
                                                                          "acodec": "E-AC3", "ch": "5.1", "langs": ["fre", "eng"]}),))
    path = "/f/Dune.2021.1080p.BluRay.x265.MULTI.mkv"
    db.file_put(path, "10", 4 * 10**9, 1700000000, {
        "v": 4, "at": 1766614440, "res": "1080p", "w": 1800, "h": 1080, "vcodec": "H.265", "vraw": "hevc", "acodec": "E-AC3",
        "ch": "5.1", "langs": ["fre", "eng"], "audio": [{"lang": "fre", "codec": "E-AC3", "ch": "5.1", "default": True, "atmos": False}],
        "subtitles": [{"lang": "fre", "forced": True}]})
    d = client.get("/api/items/10/file", params={"path": path}).json()
    assert (d["name"], d["w"], d["h"], d["res"], d["hdr"], d["partial"], d["at"]) == \
        ("Dune.2021.1080p.BluRay.x265.MULTI.mkv", 1800, 1080, "1080p", "SDR", False, 1766614440)
    assert d["audio"][0]["lang"] == "fr" and d["subtitles"] == [{"lang": "fr", "forced": True}]
    assert d["diffs"] == ["res"] and (d["server"]["res"], d["server"]["w"], d["server"]["h"]) == ("720p", 1280, 720)
    assert {h["key"]: h["same"] for h in d["hints"]} == {"res": True, "vcodec": True, "version": True, "source": None}
    assert client.get("/api/items/10/file", params={"path": "/etc/passwd"}).status_code == 404
    assert client.get("/api/items/nope/file", params={"path": path}).status_code == 404
    # Analyse d'avant le 25 décembre : sans pistes ni valeurs brutes, dit comme telle
    db.file_put(path, "10", 4 * 10**9, 1700000000, {"res": "1080p", "vcodec": "H.265"})
    assert client.get("/api/items/10/file", params={"path": path}).json()["partial"] is True


def test_taille_attendue(env):
    """Taille attendue par résolution et codec (film, épisode) : filtre « Trop gros » / « Dans la cible », tri par
    excédent ; un fichier sans taille réglée pour sa résolution et son codec n'est pas jugé."""
    from app import config, db, stats
    client, tmp, imp, calls = env
    client.post("/api/scan")
    with db.conn() as c:
        c.execute("DELETE FROM media_files")
    # Dune : film 1080p H.265 de 12 Go (cible 8) ; Severance : deux épisodes 1080p H.265 de 2 Go (cible 2,5).
    db.file_put("/f/dune.mkv", "10", 12 * 10**9, 0, {"res": "1080p", "vcodec": "H.265"})
    db.file_put("/s/e1.mkv", "20", 2 * 10**9, 0, {"res": "1080p", "vcodec": "H.265"})
    db.file_put("/s/e2.mkv", "20", 2 * 10**9, 0, {"res": "1080p", "vcodec": "H.265"})
    fc = client.get("/api/items?status=all").json()["file_counts"]
    assert fc["fit"] == {"over": 1, "ok": 1}
    ids = lambda q: [i["id"] for i in client.get("/api/items?status=all&" + q).json()["items"]]  # noqa: E731
    assert ids("fit=over") == ["10"] and ids("fit=ok") == ["20"] and ids("type=Season&fit=ok") == ["21"]
    assert ids("sort=excess")[:2] == ["10", "20"]
    # Épisodes de 3 Go : trop gros aussi ; une case vidée n'est plus jugée.
    targets = config.load()["size_targets"]
    targets["episode"]["1080p|H.265"] = "1,5"
    targets["movie"].pop("1080p|H.265")
    assert client.put("/api/settings", json={"size_targets": targets}).status_code == 200
    s = config.load()["size_targets"]
    assert s["episode"]["1080p|H.265"] == 1.5 and "1080p|H.265" not in s["movie"]
    assert client.get("/api/items?status=all").json()["file_counts"]["fit"] == {"over": 1}
    assert ids("fit=over") == ["20"]
    assert config.size_targets({"movie": {"8K|H.264": 3, "4K|VP9": 3, "4K|H.264": 0, "SD|AV1": "x"}, "x": {}}) == {"movie": {}, "episode": {}}
    assert stats.fit([("1080p", "H.265", 3 * 10**9)], "episode", s) == ("over", 15 * 10**8)
    assert stats.fit([("1080p", "MPEG-4", 9 * 10**9)], "movie", s) == (None, 0)


def test_doublon_du_serveur_meme_dossier(env):
    """Deux entrées du serveur pour un même dossier (doublon, dossier vu par deux médiathèques) : l'analyse range
    chaque fichier sous une seule ; l'autre reprend les fichiers du dossier (taille, fiche technique, fiche du titre)."""
    from app import db
    client, *_ = env
    client.post("/api/scan")
    with db.conn() as c:
        c.execute("DELETE FROM media_files")
        cols = [r[1] for r in c.execute("PRAGMA table_info(items)")]
        c.execute(f"INSERT INTO items ({','.join(cols)}) SELECT {','.join('?' if k == 'id' else k for k in cols)} "
                  "FROM items WHERE id='20'", ("99",))
        c.execute("UPDATE items SET path = path || '/' WHERE id='99'")
    db.file_put("/s/e1.mkv", "20", 2 * 10**9, 0, {"res": "1080p", "vcodec": "H.265"})
    db.file_put("/s/e2.mkv", "20", 2 * 10**9, 0, {"res": "1080p", "vcodec": "H.265"})
    items = {i["id"]: i for i in client.get("/api/items?status=all&type=Series").json()["items"]}
    assert items["99"]["size"] == items["20"]["size"] == 4 * 10**9
    m = client.get("/api/items/99").json()
    assert len(m["media"]["files"]) == 2 and m["score"]
    assert [x["id"] for x in m["links"]["ids"]] == ["99"]  # id dans le serveur, pour retrouver le doublon


def test_doublon_du_serveur_ecarte_au_scan(env):
    """Emby renvoie une série vide à côté de la vraie, sur le même dossier : le scan garde celle qui a des saisons."""
    client, tmp_path, _, calls = env
    calls["items"]["L2"].insert(0, {"Id": "30", "Type": "Series", "Name": "Severance", "ProductionYear": 2022,
                                    "Path": str(tmp_path / "series" / "Severance") + "/"})
    client.post("/api/scan")
    ids = [i["id"] for i in client.get("/api/items?status=all&type=Series").json()["items"]]
    assert ids == ["20"]


def test_caches_pendant_une_longue_analyse(env, monkeypatch):
    """Pendant l'analyse, les fiches lues changent la base : les titres ne sont refaits qu'une fois par 2 min, dès le
    début ; l'analyse finie, le prochain appel les refait. La fiche lit seulement les fichiers de son titre."""
    import time
    from app import analysis, db, stats
    client, *_ = env
    client.post("/api/scan")
    cfg = client.get("/api/settings").json()
    first = stats.titles()
    monkeypatch.setitem(analysis.STATE, "running", True)
    monkeypatch.setitem(analysis.STATE, "phase", "probe")
    monkeypatch.setitem(analysis.STATE, "started", time.time())
    db.file_put("/s/e1.mkv", "20", 3 * 10**9, 0, {"res": "1080p"})
    assert stats.titles() is first  # gardés malgré le fichier ajouté
    m = client.get("/api/items/20").json()
    assert "/s/e1.mkv" in [f["path"] for f in m["media"]["files"]]  # la fiche, elle, est à jour
    monkeypatch.setitem(analysis.STATE, "running", False)
    assert stats.titles() is not first
    assert cfg  # réglages lus : le score compte



def test_analyse_par_paquets(tmp_path, monkeypatch):
    """Analyse globale (retour du 26 décembre 2026, « Postero à la ramasse ») : les fiches lues sont gardées par paquets,
    les fichiers inchangés rattachés en une fois ; le tout sans parcours quadratique."""
    import time
    from app import analysis, db
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(analysis.config, "DATA_DIR", tmp_path / "data")
    db.init()
    rows = []
    for i in range(5):
        (tmp_path / f"F{i}").mkdir()
        (tmp_path / f"F{i}" / "f.mkv").write_bytes(b"x" * (i + 1))
        rows.append({"id": f"m{i}", "type": "Movie", "name": f"F{i}", "series_name": f"F{i}", "library": "Films", "year": 2000,
                     "path": str(tmp_path / f"F{i}" / "f.mkv"), "tmdb": str(i), "genres": "", "rating": 7, "has_primary": 1,
                     "idx": None, "original": "", "parent_id": None})
    db.replace_items(rows)
    same = str(tmp_path / "F0" / "f.mkv")
    db.file_put(same, "old", 1, (tmp_path / "F0" / "f.mkv").stat().st_mtime, {"res": "1080p", "v": analysis.TECH_V})
    puts, touched = [], []
    real_put, real_touch = db.files_put, db.files_touch
    monkeypatch.setattr(db, "files_put", lambda b: puts.append(len(b)) or real_put(b))
    monkeypatch.setattr(db, "files_touch", lambda r: touched.append(r) or real_touch(r))
    monkeypatch.setattr(db, "file_put", lambda *a: (_ for _ in ()).throw(AssertionError("une écriture par fichier")))
    monkeypatch.setattr(analysis, "probe", lambda p: {"res": "4K"})
    monkeypatch.setattr(analysis, "BATCH", 2)
    t0 = time.time()
    r = analysis.run({"path_map": []})
    assert (r["files"], r["probed"]) == (5, 4) and sorted(puts) == [2, 2] and time.time() - t0 < 5
    assert touched == [[(same, "m0")]]  # le fichier inchangé : rattaché à son titre actuel, pas relu
    files = db.files_all()
    assert files[same]["item_id"] == "m0" and sum(f["tech"]["res"] == "4K" for f in files.values()) == 4
    puts.clear(), touched.clear()
    assert analysis.run({"path_map": []})["probed"] == 0 and puts == [] and len(touched) == 1

def test_mes_filtres(env):
    """Mes filtres : enregistrés dans la base (nom unique : réenregistrer remplace), triés par nom, supprimables."""
    from app import plex
    client, *_ = env
    assert client.get("/api/filters").json() == {"filters": [], "builtin": []}  # aucun abonnement : pas de filtre prêt
    r = client.post("/api/filters", json={"name": " 4K  sans keep ", "query": "?res=4K&tag=keep&xtag=1"}).json()
    assert r["filters"] == [{"id": r["id"], "name": "4K sans keep", "query": "res=4K&tag=keep&xtag=1"}]
    client.post("/api/filters", json={"name": "4K sans keep", "query": "res=4K"})
    client.post("/api/filters", json={"name": "à revoir", "query": "status=todo"})
    f = client.get("/api/filters").json()["filters"]
    assert [(x["name"], x["query"]) for x in f] == [("4K sans keep", "res=4K"), ("à revoir", "status=todo")]
    assert client.post("/api/filters", json={"name": "x", "query": "https://ailleurs.example/"}).status_code == 400
    assert client.post("/api/filters", json={"name": "", "query": "a=1"}).status_code == 422
    assert [x["name"] for x in client.delete(f"/api/filters/{f[0]['id']}").json()["filters"]] == ["à revoir"]
    assert client.delete(f"/api/filters/{f[0]['id']}").status_code == 404
    # Plex : genres et note du public, comme Emby les donne
    assert plex._genres_rating({"Genre": [{"tag": "Drame"}], "audienceRating": 7.5}) == {"Genres": ["Drame"], "CommunityRating": 7.5}


def test_titres_des_statistiques_gardes(env):
    """Statistiques : les titres sont gardés tant que la base et les réglages n'ont pas changé ; un clic sur un filtre
    ne relit rien. Toute écriture (de ce processus ou d'un autre) les fait relire ; un journal WAL vide, non."""
    from app import stats
    client, *_ = env
    client.post("/api/scan")
    a = stats.titles()
    assert stats.titles() is a  # gardés
    wal = config.DATA_DIR / "app.db-wal"
    existed = wal.exists()
    if not existed:
        wal.touch()  # deux lectures qui se chevauchent : journal vide, rien n'a changé
    assert stats.titles() is a
    if not existed:
        wal.unlink(missing_ok=True)  # la base peut l'avoir déjà retiré (dernière connexion fermée)
    stats.snapshot()  # le relevé du jour n'efface pas le cache (il suit chaque scan)
    assert stats.titles() is a
    db.meta_set("arr_tags", {"radarr": {"1": "keep"}})  # une écriture : relus
    b = stats.titles()
    assert b is not a and b == a
    config.save({"size_targets": {"movie": {"1080p|H.264": 9}}})  # un réglage qui compte : relus
    assert stats.titles() is not b
    assert client.get("/api/stats?filters=" + '{"res":["4K"]}').status_code == 200


def test_plusieurs_sonarr(env, monkeypatch):
    """« Ajouter un service » : un 2ᵉ Sonarr (« Sonarr 4K »), rangé dans la base, clé jamais renvoyée. Une série présente
    dans les deux reçoit le tag dans chacun ; la fiche a un lien par instance ; supprimer l'instance retire ses titres."""
    from app import arr, conns, tags
    client, _tmp, _imp, calls = env
    calls["items"]["L2"][0]["ProviderIds"] = {"Tvdb": "371980"}
    client.post("/api/scan")
    st, handler, _tm = _fake_arr()
    st2, handler2, _tm2 = _fake_arr()
    st2["sonarr"]["items"][0]["id"] = 7
    st2["sonarr"]["items"][0]["statistics"]["sizeOnDisk"] = 5000

    def client_for(kind, url, key, name=""):
        h = handler2 if "4k" in url else handler
        return arr.Arr(kind, url, key, name=name, transport=httpx.MockTransport(h(kind)))
    monkeypatch.setattr(deps, "make_arr", lambda kind, cfg=None: client_for(
        conns.kind_of(kind), conns.get(kind, cfg)["url"], "k-" + conns.kind_of(kind), conns.get(kind, cfg)["name"]))
    monkeypatch.setattr(deps, "new_arr", client_for)
    config.save({"sonarr_url": "http://sonarr:8989", "sonarr_key": "k-sonarr", "streaming_tags": {}})
    config.forget(["radarr_url", "radarr_key"])  # Sonarr seulement
    try:
        # Test avant l'ajout, avec les valeurs tapées ; puis ajout et doublon de nom refusé
        r = client.post("/api/connections/test", json={"kind": "sonarr", "url": "sonarr-4k:8989", "key": "k-sonarr"}).json()
        assert r == {"ok": True, "detail": "Sonarr 7.0"}
        c = client.post("/api/connections", json={"kind": "sonarr", "name": "Sonarr 4K", "url": "sonarr-4k:8989", "key": "k-sonarr"}).json()
        assert c["id"] == "sonarr-2"
        rows = {i["id"]: i for i in c["arr"]}
        assert rows["sonarr-2"]["name"] == "Sonarr 4K" and rows["sonarr-2"]["url"] == "http://sonarr-4k:8989"
        assert "key" not in rows["sonarr-2"] and "k-sonarr" not in json.dumps(c)
        assert client.post("/api/connections", json={"kind": "sonarr", "name": "sonarr 4k", "url": "x:1", "key": "k"}).status_code == 400
        assert client.post("/api/connections", json={"kind": "lidarr", "url": "x:1", "key": "k"}).status_code == 400
        tags.sync()
        assert {(m["service"], m["arr_id"]) for m in db.arr_media()} == {("sonarr", 5), ("sonarr-2", 7)}
        # La série est dans les deux : un seul titre, tailles additionnées, un lien par instance
        d = client.get("/api/items/20").json()
        assert d["status"] == "todo"  # le statut du titre n'est pas remplacé par l'instance
        assert d["arr"]["size"] == 7000 and [p["name"] for p in d["arr"]["pages"]] == ["Sonarr", "Sonarr 4K"]
        assert d["arr"]["pages"][1]["url"] == "http://sonarr-4k:8989/series/severance"
        assert tags.overview()["total"]["count"] == 1
        # Tag posé : dans chaque instance ; aperçu par instance
        pv = client.post("/api/tags/preview", json={"items": ["20"], "label": "keep"}).json()
        assert pv["change"] == {"sonarr": 1, "sonarr-2": 1} and pv["names"]["sonarr-2"] == "Sonarr 4K"
        assert client.post("/api/tags/apply", json={"items": ["20"], "label": "keep"}).json()["done"] == 1
        assert st["sonarr"]["items"][0]["tags"] and st2["sonarr"]["items"][0]["tags"]
        assert client.get("/api/items/20").json()["arr"]["tags"] == ["keep"]
        ev = next(e for e in db.events(0) if e["action"] == "apply")
        assert ev["detail"]["items"] == [["Severance", "Sonarr, Sonarr 4K", "done"]]
        # Renommer et changer l'adresse : sur un autre port, la clé est à retaper (audit SEC-25) ; une clé vide garde
        # l'enregistrée sur le même hôte et le même port
        r = client.put("/api/connections/sonarr-2", json={"name": "Sonarr UHD", "url": "http://sonarr-4k:8990", "key": ""})
        assert r.status_code == 400 and "retapez" in r.json()["detail"]
        assert client.post("/api/connections/test?iid=sonarr-2", json={"kind": "sonarr", "url": "http://ailleurs:8989"}).json()["ok"] is False
        client.put("/api/connections/sonarr-2", json={"url": "http://sonarr-4k:8990", "key": "k-sonarr"})
        c = client.put("/api/connections/sonarr-2", json={"name": "Sonarr UHD", "url": "http://sonarr-4k:8990/", "key": ""}).json()
        assert next(i for i in c["arr"] if i["id"] == "sonarr-2")["name"] == "Sonarr UHD"
        assert conns.get("sonarr-2")["key"] == "k-sonarr"
        # Supprimer : ses titres et ses tags partent, la première instance reste
        client.post("/api/connections/sonarr-2/forget")
        assert conns.get("sonarr-2") is None and {m["service"] for m in db.arr_media()} == {"sonarr"}
        assert [i["id"] for i in client.get("/api/connections").json()["arr"] if i["kind"] == "sonarr"] == ["sonarr"]
        acts = sorted(((e["ts"], e["id"]), e["detail"].get("name"), e["detail"]["state"]) for e in db.events(0) if e["action"] == "connection")
        assert [a[1:] for a in acts[-4:]] == [("Sonarr 4K", "added"), ("Sonarr 4K", "changed"), ("Sonarr UHD", "changed"),
                                              ("Sonarr UHD", "removed")]
    finally:
        for i in conns.listed():
            if not i["primary"]:
                db.conn_delete(i["id"])
        config.forget(["sonarr_url", "sonarr_key", "sonarr_name"])
        db.arr_clear("sonarr")
        db.meta_set("arr_tags", None)


def test_deux_serveurs(env, monkeypatch):
    """Étape 2 de « Ajouter un service » : un 2ᵉ serveur (« Emby 4K »). Ses titres déjà connus ne sont pas doublés
    (Dune par TMDB, Severance et sa saison par nom et année) ; Arrival, qu'il est seul à avoir, est ajouté.
    L'affiche posée l'est sur les deux, avec une sauvegarde sur chacun ; le retour remet l'ancienne sur chacun."""
    from app import servers
    client, tmp, _imp, calls = env
    posts2, info = [], {"Id": "srv4k", "ServerName": "Emby 4K", "Version": "4.9"}
    items2 = {
        "M": [{"Id": "a1", "Type": "Movie", "Name": "Dune", "ProductionYear": 2021, "Path": "/4k/Dune.mkv",
               "ProviderIds": {"Tmdb": "438631"}, "ImageTags": {"Primary": "x"}},
              {"Id": "c1", "Type": "Movie", "Name": "Arrival", "ProductionYear": 2016, "Path": "/4k/Arrival.mkv",
               "ProviderIds": {"Tmdb": "329865"}}],
        "S": [{"Id": "b1", "Type": "Series", "Name": "Severance", "ProductionYear": 2022, "Path": "/4k/Severance"},
              {"Id": "b2", "Type": "Season", "Name": "Season 1", "IndexNumber": 1, "SeriesId": "b1", "ParentId": "b1",
               "SeriesName": "Severance", "Path": "/4k/Severance/Season 1"},
              {"Id": "b3", "Type": "Season", "Name": "Season 2", "IndexNumber": 2, "SeriesId": "b1", "ParentId": "b1",
               "SeriesName": "Severance", "Path": "/4k/Severance/Season 2"}],
    }

    def handler2(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path in ("/System/Info/Public", "/emby/System/Info/Public", "/emby/System/Info"):
            return httpx.Response(200, json=info)
        if path == "/emby/Library/VirtualFolders":
            return httpx.Response(200, json=[{"Name": "Films 4K", "CollectionType": "movies", "ItemId": "M"},
                                             {"Name": "Séries", "CollectionType": "tvshows", "ItemId": "S"}])
        if path == "/emby/Items":
            rows = items2[req.url.params["ParentId"]]
            return httpx.Response(200, json={"Items": rows, "TotalRecordCount": len(rows)})
        if path.startswith("/emby/Items/") and path.endswith("/Images/Primary"):
            if req.method == "POST":
                posts2.append(path)
                return httpx.Response(204)
            return httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"})
        if path.endswith("/Refresh"):
            return httpx.Response(204)
        return httpx.Response(404)
    monkeypatch.setattr(deps, "new_server", lambda kind, url, key: Emby(url, key, transport=httpx.MockTransport(handler2), kind=kind))
    client.post("/api/scan")
    # Test avant l'ajout, puis ajout : nommé, rangé dans la base, clé jamais renvoyée
    assert client.post("/api/connections/test", json={"kind": "emby", "url": "emby4k:8096", "key": "k4"}).json() == \
        {"ok": True, "detail": "Emby 4K 4.9"}
    assert client.post("/api/connections", json={"kind": "emby", "name": "emby", "url": "e:1", "key": "k"}).status_code == 400
    c = client.post("/api/connections", json={"kind": "emby", "name": "Emby 4K", "url": "emby4k:8096", "key": "k4"}).json()
    assert c["id"] == "server-2" and c["servers"][0]["name"] == "Emby 4K" and "k4" not in json.dumps(c)
    r = client.post("/api/scan").json()
    by = {i["id"]: i for i in db.all_items()}
    assert {"10", "20", "21", "server-2_c1", "server-2_b3"} == set(by)  # pas de doublon ; Arrival et la saison 2 ajoutés
    assert by["server-2_b3"]["parent_id"] == "20" and by["server-2_c1"]["library"] == "Films 4K"
    assert r["total"] == 5
    assert {m["rid"] for m in db.mirrors("10")} == {"a1"} and {m["rid"] for m in db.mirrors("21")} == {"b2"}
    conn = client.get("/api/connections").json()
    assert conn["servers"][0]["count"] == 3 and conn["servers"][0]["read"]  # Dune, Arrival, Severance
    # Fiche : un lien par serveur
    d = client.get("/api/items/10").json()
    assert d["links"]["servers"][-1]["name"] == "Emby 4K"
    assert "srv4k" in d["links"]["servers"][-1]["url"] and "a1" in d["links"]["servers"][-1]["url"]
    # Pose : sur les deux serveurs, sauvegarde de l'ancienne affiche du 2ᵉ ; titre propre au 2ᵉ : sur lui seul
    src = {"kind": "emby", "ref": "10"}
    config.save({"write_mode": "api"})
    out = client.post("/api/apply", json={"item_id": "10", "source": src, "style": None, "dry_run": False}).json()
    assert posts2 == ["/emby/Items/a1/Images/Primary"]
    m = out["detail"]["servers"][0]
    assert m["ok"] and m["name"] == "Emby 4K" and Path(m["backup"]).is_file()
    client.post("/api/apply", json={"item_id": "server-2_c1", "source": {"kind": "emby", "ref": "server-2_c1"},
                                    "style": None, "dry_run": False})
    assert posts2[-1] == "/emby/Items/c1/Images/Primary"
    assert "api_only" in client.get("/api/items/server-2_c1").json()["target"]  # pas de fichier : chemins d'un autre serveur
    assert client.get("/api/emby-image/server-2_c1").status_code == 200
    # Retour : l'ancienne affiche renvoyée au 2ᵉ serveur aussi
    n = len(posts2)
    assert client.post(f"/api/history/{out['history_id']}/restore").status_code == 200
    assert posts2[n:] == ["/emby/Items/a1/Images/Primary"]
    # Suppression du serveur : ses titres propres et ses rapprochements retirés
    assert client.post("/api/connections/server-2/forget").status_code == 200
    assert {i["id"] for i in db.all_items()} == {"10", "20", "21"} and not db.mirrors("10")
    assert servers.extras() == []


def test_reglages_et_secret_en_base(tmp_path, monkeypatch):
    """Choix du 22 décembre 2026 : réglages et secret des sessions dans la base ; les anciens fichiers sont repris au
    premier chargement puis supprimés ; le diagnostic tpdb-last-page.html n'existe plus."""
    from app import auth as _auth, config as _config, db as _db
    monkeypatch.setattr(_config, "DATA_DIR", tmp_path)
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    (tmp_path / "settings.json").write_text('{"emby_url": "http://emby:8096", "emby_key": "cle"}')
    (tmp_path / "session_secret").write_text("ancien-secret\n")
    (tmp_path / "tpdb-last-page.html").write_text("<html>")
    _db.init()
    assert _config.load()["emby_key"] == "cle" and not (tmp_path / "settings.json").exists()
    assert _auth._secret() == b"ancien-secret" and not (tmp_path / "session_secret").exists()
    assert not (tmp_path / "tpdb-last-page.html").exists()
    _config.save({"tmdb_key": "t"})
    assert _config.load()["tmdb_key"] == "t" and _config.load()["emby_key"] == "cle"
    assert _auth._secret() == b"ancien-secret"  # gardé : les sessions ouvertes restent valides
    assert sorted(p.name for p in tmp_path.iterdir() if not p.name.startswith("app.db")) == []
    assert (tmp_path / "app.db").stat().st_mode & 0o077 == 0  # la base garde les clés : lisible par Postero seul


def test_suppression_de_medias(env, monkeypatch):
    """Suppression (choix du 22 décembre 2026) : coupée par défaut pour chaque instance ; un titre protégé (keep) n'est
    jamais supprimé ; aperçu puis suppression : titre, fichiers et exclusion dans Radarr ou Sonarr, demande Seerr
    retirée ; des saisons seulement ; retiré de la Médiathèque et noté au journal."""
    from app import arr, tags
    client, *_rest, calls = env
    calls["items"]["L2"][0]["ProviderIds"] = {"Tvdb": "371980", "Tmdb": "95396"}
    client.post("/api/scan")
    st, handler, _tm = _fake_arr()
    seerr_calls = []

    def seerr_h(req: httpx.Request) -> httpx.Response:
        seerr_calls.append((req.method, req.url.path))
        if req.url.path == "/api/v1/tv/95396":
            return httpx.Response(200, json={"mediaInfo": {"id": 42}})
        if req.url.path == "/api/v1/media/42" and req.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(404)
    monkeypatch.setattr(deps, "make_arr", lambda kind, cfg=None: arr.Arr(
        kind, (cfg or config.load())[kind + "_url"], "k-" + kind, transport=httpx.MockTransport(handler(kind))))
    monkeypatch.setattr(deps, "make_seerr", lambda cfg=None: arr.Seerr("http://seerr:5055", "k", transport=httpx.MockTransport(seerr_h)))
    config.save({"radarr_url": "http://radarr:7878", "radarr_key": "k-radarr", "sonarr_url": "http://sonarr:8989",
                 "sonarr_key": "k-sonarr", "seerr_url": "http://seerr:5055", "seerr_key": "k", "streaming_tags": {}})
    try:
        tags.sync()
        assert config.load()["protected_tags"] == ["keep"] and config.load()["delete_allowed"] == []
        # Rien d'autorisé : Severance bloquée ; Dune protégée par keep
        pv = client.post("/api/delete/preview", json={"items": ["10", "20"]}).json()
        assert pv["rows"] == [] and [x["name"] for x in pv["protected"]] == ["Dune"] and pv["protected"][0]["tags"] == ["keep"]
        assert pv["blocked"] == [{"id": "20", "name": "Severance", "services": ["Sonarr"]}]
        assert client.post("/api/delete", json={"items": ["20"]}).status_code == 400
        assert config.save({"delete_allowed": ["radarr", "x", "sonarr", "seerr", "sonarr"]})["delete_allowed"] == ["radarr", "sonarr", "seerr"]
        # Saisons : leurs tailles ; la saison 2 seulement (fichiers effacés, plus suivie), sans toucher Seerr
        assert client.get("/api/delete/seasons/20").json() == [{"season": 1, "size": 1200}, {"season": 2, "size": 800}]
        pv = client.post("/api/delete/preview", json={"items": [], "seasons": {"20": [2]}}).json()
        assert [(r["name"], r["seasons"], r["size"], r["names"]) for r in pv["rows"]] == [("Severance", [2], 800, ["Sonarr"])]
        assert pv["seerr"] is False and pv["size"] == 800
        r = client.post("/api/delete", json={"items": [], "seasons": {"20": [2]}}).json()
        assert r == {"done": 1, "bytes": 800, "failed": []}
        sev = st["sonarr"]["items"][0]
        assert [x["monitored"] for x in sev["seasons"]] == [True, False] and [f["id"] for f in st["sonarr"]["files"]] == [31]
        assert seerr_calls == [] and "20" in {i["id"] for i in client.get("/api/items?status=all").json()["items"]}
        # Saison cochée dans la Médiathèque + toutes les saisons = la série entière ; Dune (keep) écartée
        pv = client.post("/api/delete/preview", json={"items": ["10", "21"], "seasons": {"20": [2]}}).json()
        assert [(r["name"], r["seasons"]) for r in pv["rows"]] == [("Severance", None)] and pv["seerr"] is True
        assert [x["name"] for x in pv["protected"]] == ["Dune"] and pv["per"] == {"Sonarr": 1}
        r = client.post("/api/delete", json={"items": ["10", "20"]}).json()
        assert r["done"] == 1 and r["bytes"] == 2000 and r["failed"] == []
        assert st["sonarr"]["deleted"] == [(5, {"deleteFiles": "true", "addImportListExclusion": "true"})]
        assert st["radarr"].get("deleted") is None and len(st["radarr"]["items"]) == 2  # Dune gardée
        assert ("DELETE", "/api/v1/media/42") in seerr_calls
        ids = {i["id"] for i in client.get("/api/items?status=all").json()["items"]}
        assert "20" not in ids and "21" not in ids and "10" in ids
        assert ("sonarr", 5) not in {(m["service"], m["arr_id"]) for m in db.arr_media()}
        ev = [e for e in db.events(0) if e["action"] == "delete_media"]
        assert [e["detail"]["items"] for e in ev][0] == [["Severance", "series", [], "Sonarr"]]
        assert ev[0]["detail"]["seerr"] is True and ev[0]["undo"] is None
        # Une instance supprimée sort des autorisées
        client.post("/api/connections/sonarr/forget")
        assert config.load()["delete_allowed"] == ["radarr", "seerr"]
    finally:
        config.forget(["seerr_url", "seerr_key"])


def test_suppression_des_fichiers_seuls(env, monkeypatch):
    """Retour du 26 décembre 2026 : effacer les fichiers d'un film, d'une série, d'une saison ou d'un épisode sans
    retirer le titre de Radarr ni de Sonarr ; pas de sauvegarde dans Postero ; le suivi reste ce qu'il était ;
    « Chercher une autre sortie ensuite » ; suivi d'une saison et d'un épisode ; noté au journal."""
    from app import arr, tags
    client, *_rest, calls = env
    calls["items"]["L2"][0]["ProviderIds"] = {"Tvdb": "371980", "Tmdb": "95396"}
    client.post("/api/scan")
    st, handler, _tm = _fake_arr()
    st["radarr"]["items"][0].update({"tags": [], "monitored": True})
    monkeypatch.setattr(deps, "make_arr", lambda kind, cfg=None: arr.Arr(
        kind, (cfg or config.load())[kind + "_url"], "k-" + kind, transport=httpx.MockTransport(handler(kind))))
    config.save({"radarr_url": "http://radarr:7878", "radarr_key": "k-radarr", "sonarr_url": "http://sonarr:8989",
                 "sonarr_key": "k-sonarr", "streaming_tags": {}})
    tags.sync()
    # Saisons, épisodes et fichiers, avec leur suivi
    p = client.get("/api/activity/parts", params={"instance": "sonarr", "arr_id": 5}).json()
    assert [(e["season"], e["episode"], e["file"], e["size"], e["monitored"]) for e in p["episodes"]] == [
        (1, 1, 31, 1200, True), (2, 1, 32, 500, True), (2, 2, 33, 300, False)]
    assert p["seasons"] == [{"season": 1, "monitored": True}, {"season": 2, "monitored": True}] and p["kind"] == "sonarr"
    assert client.get("/api/activity/parts", params={"instance": "radarr", "arr_id": 1}).json()["files"] == [
        {"id": 41, "name": "Dune (2021).mkv", "size": 1000}]
    # Suppression coupée par défaut
    assert client.post("/api/delete/files", json={"item": "20", "episodes": [[2, 1]]}).status_code == 400
    config.save({"delete_allowed": ["radarr", "sonarr"]})
    # Un épisode : son fichier seul, il reste suivi même si Sonarr l'enlève, puis une recherche de cet épisode
    st["sonarr"]["unmonitor_deleted"] = True
    r = client.post("/api/delete/files", json={"item": "20", "episodes": [[2, 1]], "search": True}).json()
    assert r == {"bytes": 500, "failed": [], "search": True}
    assert [f["id"] for f in st["sonarr"]["files"]] == [31, 33] and st["sonarr"]["items"][0]["title"] == "Severance"
    assert st["sonarr"]["monitor"] == [([102], True)] and st["sonarr"]["commands"] == [{"name": "EpisodeSearch", "episodeIds": [102]}]
    # Une saison : l'épisode non suivi le reste ; plus rien à effacer ensuite
    r = client.post("/api/delete/files", json={"item": "20", "seasons": [2]}).json()
    assert r["bytes"] == 300 and [f["id"] for f in st["sonarr"]["files"]] == [31] and len(st["sonarr"]["monitor"]) == 1
    assert client.post("/api/delete/files", json={"item": "20", "seasons": [2]}).status_code == 400
    # « Remplacer » (Recommandations) : le film, non suivi, voit son fichier effacé et repasse en suivi ; Dune reste dans Radarr
    st["radarr"]["items"][0]["monitored"] = False
    rp = client.get("/api/delete/replace/10").json()
    assert rp["ok"] and (rp["kind"], rp["service"]) == ("radarr", "Radarr") and "path" in rp
    r = client.post("/api/delete/files", json={"item": "10", "monitor": True}).json()
    assert r["bytes"] == 1000 and st["radarr"]["mfiles"] == [] and st["radarr"]["items"][0]["monitored"] is True
    assert st["radarr"].get("deleted") is None and "10" in {i["id"] for i in client.get("/api/items?status=all").json()["items"]}
    ev = [e["detail"] for e in db.events(0) if e["action"] == "delete_files"]
    assert [(d["name"], d["what"], d["episodes"], d["seasons"], d["bytes"], d["search"]) for d in ev] == [
        ("Dune", "film", [], [], 1000, False), ("Severance", "seasons", [], [2], 300, False),
        ("Severance", "episodes", ["S02E01"], [], 500, True)]
    # Un titre protégé n'est jamais touché
    st["radarr"]["items"][0]["tags"] = [1]
    tags.sync()
    assert client.post("/api/delete/files", json={"item": "10"}).status_code == 400
    assert client.get("/api/delete/replace/10").json() == {"ok": False, "why": "Titre protégé par le tag keep"}
    # Suivi d'une saison (avec ses épisodes) et d'un épisode
    client.post("/api/activity/monitor", json={"instance": "sonarr", "arr_id": 5, "on": False, "season": 1, "label": "saison 1"})
    assert st["sonarr"]["items"][0]["seasons"][0]["monitored"] is False and st["sonarr"]["monitor"][-1] == ([101], False)
    client.post("/api/activity/monitor", json={"instance": "sonarr", "arr_id": 5, "on": True, "episode_ids": [103], "label": "S02E02"})
    assert st["sonarr"]["monitor"][-1] == ([103], True)
    ev = [e for e in db.events(0) if e["action"] == "monitor"]
    assert ev[0]["detail"]["part"] == "S02E02" and ev[1]["detail"]["part"] == "saison 1"


def test_score_filtres_fiche_accueil_statistiques(env):
    """Score : filtres Score (niveau) et Recommandations de la Médiathèque, tuile de la fiche, Accueil, anneau des
    Statistiques, Réglages › Score ; coupé, il disparaît partout."""
    from app import config, db
    client, *_ = env
    client.post("/api/scan")
    client.put("/api/settings", json={"score_enabled": True, "score_points": {}, "score_rules": {},
                                      "size_targets": config.SIZE_TARGETS})
    with db.conn() as c:
        c.execute("DELETE FROM media_files")
    db.file_put("/f/dune.mkv", "10", 20 * 10**9, 0, {"res": "4K", "vcodec": "H.265", "acodec": "TrueHD", "ch": "7.1",
                                                     "hdr": "Dolby Vision", "langs": ["fre", "eng"]})
    db.file_put("/s/Season 1/S01E01.mkv", "20", 10**6, 0, {"res": "SD", "vcodec": "MPEG-4", "acodec": "MP3", "ch": "2.0",
                                                          "langs": ["eng"]})
    fc = client.get("/api/items?status=all").json()["file_counts"]
    assert fc["score"] == {"5": 1, "2": 1} and fc["reco"] == {"quality": 1, "languages": 1, "none": 1}
    ids = lambda q: [i["id"] for i in client.get("/api/items?status=all&" + q).json()["items"]]  # noqa: E731
    assert ids("score=5") == ["10"] and ids("reco=languages") == ["20"] and ids("reco=none") == ["10"]
    d = client.get("/api/items/20").json()["score"]
    assert d["score"] == 23 and d["level"] == 2 and any("française" in r["text"] for r in d["recs"])
    s1 = d["seasons"][0]  # chaque saison : son score, ses parties et sa fiche courte (fiche, « Saisons et épisodes »)
    assert (s1["season"], s1["count"], s1["res"], s1["ch"]) == (1, 1, "SD", "2.0") and set(s1["parts"]) == set(d["parts"])
    h = client.get("/api/home").json()["score"]
    assert h["avg"] == round((100 + 23) / 2) and h["movies"] == 100 and h["series"] == 23
    assert [x["id"] for x in h["lowest"]] == ["20", "10"] and h["to_improve"] == 1 and h["reco"]["quality"] == 1
    ring = client.get("/api/stats?by=count").json()["rings"]["level"]
    assert [(r["key"], r["value"]) for r in ring] == [("5", 1), ("2", 1)]
    # Page Recommandations : seulement les titres à améliorer, leurs textes, le nombre par type
    rc = client.get("/api/recommendations").json()
    assert rc["enabled"] and rc["total"] == 1 and [i["id"] for i in rc["items"]] == ["20"] and rc["counts"]["quality"] == 1
    assert rc["items"][0]["score"] == 23 and any("française" in r["text"] for r in rc["items"][0]["recs"])
    # « Je suis au courant, j'ignore » : la recommandation sort des comptes, se revoit et se reprend
    rule = next(r["rule"] for r in rc["items"][0]["recs"] if r["type"] == "quality")
    assert client.post("/api/recommendations/ignore", json={"id": "20", "rule": "nope"}).status_code == 400
    assert client.post("/api/recommendations/ignore", json={"id": "20", "rule": rule}).json() == {"ok": True}
    rc = client.get("/api/recommendations").json()
    it = rc["items"][0]
    assert rule not in [r["rule"] for r in it["recs"]] and [r["rule"] for r in it["ignored"]] == [rule] and rc["ignored"] == 1
    assert rc["counts"]["quality"] == 0 and client.get("/api/home").json()["score"]["reco"]["quality"] == 0
    assert client.post("/api/recommendations/ignore", json={"id": "20"}).json()["ok"]  # toutes celles du titre
    rc = client.get("/api/recommendations").json()
    assert rc["total"] == 0 and rc["items"][0]["recs"] == [] and rc["ignored"] == 1
    assert client.post("/api/recommendations/ignore", json={"id": "20", "on": False}).json()["ok"]  # tout reprendre
    rc = client.get("/api/recommendations").json()
    assert rc["total"] == 1 and rc["items"][0]["ignored"] == [] and rc["counts"]["quality"] == 1
    j = [e["action"] for e in client.get("/api/journal?days=1").json() if e["kind"] == "title"]
    assert j[:3] == ["reco_restore", "reco_ignore", "reco_ignore"]
    # Claude (MCP) lit la même médiathèque : fiche technique, score, filtres, fiche d'un titre, statistiques
    from app import mcp
    from app.errors import UserError
    lib = mcp.call("get_library", {}, False)["items"]
    dune = next(i for i in lib if i["id"] == "10")
    assert dune["res"] == "4K" and dune["langs"] == "MULTI" and dune["score"] == 100 and dune["level"] == 5 and dune["reco"] == []
    assert [i["id"] for i in mcp.call("get_library", {"reco": "languages"}, False)["items"]] == ["20"]
    assert [i["id"] for i in mcp.call("get_library", {"res": ["4k", "720p"], "level": 5}, False)["items"]] == ["10"]
    assert [i["id"] for i in mcp.call("get_library", {"sort": "score"}, False)["items"]][:2] == ["20", "10"]
    t = mcp.call("get_title", {"id": "20"}, False)
    assert t["type"] == "serie" and t["summary"]["res"] == "SD" and t["seasons"][0]["season"] == 1 and t["files"] == []
    assert t["score"]["score"] == 23 and any("française" in r["text"] for r in t["score"]["recs"])
    assert mcp.call("get_title", {"id": "20", "season": 1}, False)["files"][0]["vcodec"] == "MPEG-4"
    assert mcp.call("get_title", {"id": "10"}, False)["files"][0]["hdr"] == "Dolby Vision"
    st = mcp.call("get_stats", {"by": "count"}, False)
    assert st["titles"] == 2 and st["score"]["avg"] == h["avg"] and {"value": "4K", "count": 1, "pct": 50.0} in st["rings"]["res"]
    with pytest.raises(mcp.ArgError):
        mcp.call("get_library", {"level": {"x": 1}}, False)
    with pytest.raises(UserError):
        mcp.call("get_title", {"id": "nope"}, False)
    s = client.get("/api/score/settings").json()
    assert s["points"]["res"]["4K"] == 25 and s["rules"]["no_french_audio"] == {"on": True, "sev": 2} and s["meta"]["low_score"]["params"] == ["score"]
    pv = client.post("/api/score/preview", json={"text": "4K", "crit": [{"f": "res", "op": "is", "v": "4K"}]}).json()
    assert pv["count"] == 1 and len(pv["names"]) == 1
    assert client.post("/api/score/preview", json={"text": "x", "crit": [{"f": "nope"}]}).json() == {"count": 0, "names": []}
    assert client.put("/api/settings", json={"score_rules": {"no_french_audio": {"on": False}}}).status_code == 200
    assert client.get("/api/items?status=all").json()["file_counts"]["reco"] == {"quality": 1, "none": 1}
    assert client.get("/api/recommendations").json()["unanalysed"] >= 0
    assert client.put("/api/settings", json={"reco_enabled": False}).status_code == 200  # « Proposer des recommandations » coupé
    rc = client.get("/api/recommendations").json()
    assert (rc["enabled"], rc["score"]) == (False, True) and client.get("/api/items/20").json()["score"]["recs"] == []
    client.put("/api/settings", json={"reco_enabled": True})
    assert client.put("/api/settings", json={"score_enabled": False}).status_code == 200
    assert client.get("/api/items/20").json()["score"] is None and client.get("/api/home").json()["score"] is None
    assert client.get("/api/recommendations").json() == {"enabled": False, "score": False, "items": [], "counts": {}, "total": 0, "ignored": 0}
    assert client.get("/api/items?status=all").json()["file_counts"]["score"] == {}


def test_fiche_canaux_audio(env):
    """Fiche d'une série : les canaux audio de chaque épisode et de la saison (ils comptent dans la note Audio)."""
    from app import config, db, stats
    client, *_ = env
    client.post("/api/scan")
    with db.conn() as c:
        c.execute("DELETE FROM media_files")
    db.file_put("/s/S01E01.mkv", "20", 10**9, 0, {"res": "1080p", "vcodec": "H.265", "acodec": "E-AC3", "ch": "2.0"})
    db.file_put("/s/S01E02.mkv", "20", 10**9, 0, {"res": "1080p", "vcodec": "H.265", "acodec": "E-AC3", "ch": "5.1"})
    db.file_put("/s/S01E03.mkv", "20", 10**9, 0, {"res": "1080p", "vcodec": "H.265", "acodec": "E-AC3", "ch": "5.1"})
    it = db.get_item("20")
    m = stats.media_files(it, config.load())
    assert [f["ch"] for f in m["files"]] == ["2.0", "5.1", "5.1"]
    assert m["summary"]["ch"] == "5.1" and m["summary"]["ch_other"] == [["2.0", 1]]


def test_collections_page(env, monkeypatch):
    """Collections (maquette 8) : liste avec le nombre de titres, une collection et ses titres, les films de la saga
    TMDB qui manquent, ajout et retrait par l'API d'Emby, notés au Journal avec la liste d'avant, et « Annuler »."""
    client, tmp, imp, calls = env
    calls["libs"].append({"Name": "Collections", "CollectionType": "boxsets", "ItemId": "L9"})
    calls["items"]["L9"] = [{"Id": "90", "Type": "BoxSet", "Name": "Dune - Saga", "Path": "/config/collections/Dune [boxset]",
                             "ProviderIds": {"Tmdb": "726871"}}]
    calls["items"]["90"] = []
    client.post("/api/scan")
    from app import collections
    from app.tmdb import Tmdb
    collections.forget()
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb("k", transport=httpx.MockTransport(lambda req: httpx.Response(503))))
    r = client.get("/api/collections").json()
    assert r["items"] == [{"id": "90", "title": "Dune - Saga", "count": 0, "kinds": [], "years": None,
                           "added": r["items"][0]["added"], "poster": r["items"][0]["poster"], "names": [],
                           "pv": r["items"][0]["pv"]}]
    # Candidats : films et séries pas encore dans la collection, avec une recherche
    assert [i["id"] for i in client.get("/api/collections/90/candidates").json()["items"]] == ["10", "20"]
    assert [i["id"] for i in client.get("/api/collections/90/candidates?q=dun").json()["items"]] == ["10"]
    assert client.post("/api/collections/90/items", json={"add": ["21"]}).status_code == 400  # une saison : non
    assert client.post("/api/collections/90/items", json={"add": ["10", "20"]}).json() == {"ok": True, "changed": 2}
    assert calls["coll"][-1] == ("POST", "90", ["10", "20"])
    d = client.get("/api/collections/90").json()
    assert [i["id"] for i in d["items"]] == ["10", "20"] and d["editable"] and d["missing"] == []  # TMDB ne répond pas
    c = client.get("/api/collections").json()["items"][0]
    assert c["count"] == 2 and len(c["names"]) == 2 and c["years"] and c["years"][0] <= c["years"][1]
    assert client.post("/api/collections/90/items", json={"remove": ["20"]}).json()["changed"] == 1
    assert calls["coll"][-1] == ("DELETE", "90", ["20"])
    assert client.post("/api/collections/90/items", json={"remove": ["20"]}).json()["changed"] == 0  # déjà retiré
    j = [e for e in client.get("/api/journal?days=1").json() if e["kind"] == "collections"]
    assert [e["detail"]["removed"] for e in j] == [["Severance"], []]
    assert j[1]["detail"]["added"] == ["Dune", "Severance"] and j[0]["can_undo"]
    assert client.post(f"/api/journal/{j[0]['id'][1:]}/undo").json()["ok"]  # Annuler : la série revient
    assert calls["coll"][-1] == ("POST", "90", ["20"])
    assert [i["id"] for i in client.get("/api/collections/90").json()["items"]] == ["10", "20"]
    # La grille de la Médiathèque ne montre plus les collections
    assert "90" not in {i["id"] for i in client.get("/api/items?status=all").json()["items"]}
    # TMDB répond : les films de la saga qui manquent, sortis ou non

    def tmdb(req):
        assert req.url.path == "/3/collection/726871"
        return httpx.Response(200, json={"parts": [{"id": 438631, "title": "Dune", "release_date": "2021-09-15"},
                                                   {"id": 693134, "title": "Dune : Deuxième partie", "release_date": "2024-02-27",
                                                    "poster_path": "/p.jpg"},
                                                   {"id": 1170608, "title": "Dune : Messie", "release_date": "2099-12-18"}]})
    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Tmdb("k", transport=httpx.MockTransport(tmdb)))
    client.put("/api/settings", json={"tmdb_key": "k"})
    collections.forget()
    m = client.get("/api/collections/90").json()["missing"]
    assert [(x["tmdb"], x["year"], x["released"]) for x in m] == [(693134, 2024, True), (1170608, 2099, False)]
    assert m[0]["poster"] == "https://image.tmdb.org/t/p/w342/p.jpg"
    assert "state" not in m[0]  # sans Seerr : rien à dire
    # Complétude de la saga dans la liste (maquette m69 A) : films sortis présents sur films sortis, gardés par la fiche
    assert client.get("/api/collections").json()["items"][0]["parts"] == [1, 2]
    # Avec Seerr : un film déjà demandé n'a plus de bouton (retour du 26 décembre 2026, erreur 409 sinon)
    from app import arr

    def seerr_h(req):
        if req.url.path == "/api/v1/movie/693134":
            return httpx.Response(200, json={"mediaInfo": {"status": 2, "requests": [{"status": 1}]}})
        return httpx.Response(200, json={})
    monkeypatch.setattr(deps, "make_seerr", lambda cfg=None: arr.Seerr("http://seerr:5055", "k", transport=httpx.MockTransport(seerr_h)))
    config.save({"seerr_url": "http://seerr:5055", "seerr_key": "k"})
    try:
        d = client.get("/api/collections/90").json()
        assert d["seerr"] and [x["state"] for x in d["missing"]] == ["requested", ""]
    finally:  # les tests suivants partent sans Seerr
        config.forget(["seerr_url", "seerr_key"])


def test_genres_rapproches_sans_fusion(env):
    """Retour du 26 décembre 2026 : « Comedy » et « Comédie » ne font qu'un genre dans la Médiathèque et les
    Statistiques (nom français, traduit par l'interface), sans rien écrire dans le serveur ; un ancien filtre
    « Comedy » trouve les deux."""
    client, tmp, imp, calls = env
    calls["items"]["L1"][0]["Genres"] = ["Comedy"]
    calls["items"]["L1"].append({"Id": "11", "Type": "Movie", "Name": "Arrival", "Path": "/m/Arrival.mkv", "Genres": ["Comédie", "sci-fi"]})
    client.post("/api/scan")
    bars = {b["label"]: b["count"] for b in client.get("/api/stats?kind=all&by=count&filters=%7B%7D").json()["genres"]["bars"]}
    assert bars.get("Comédie") == 2 and "Comedy" not in bars and bars.get("Science-Fiction") == 1
    for v in ("Comedy", "Comédie"):
        assert {it["id"] for it in client.get(f"/api/items?genre={v}").json()["items"]} >= {"10", "11"}
    assert not calls.get("saved")
    assert {x["name"]: x["canon"] for x in client.get("/api/genres").json()["genres"]}["Comedy"] == "Comédie"


def test_genres_fusion(env):
    """Réglages › Genres (maquette 3) : doublons anglais / français et écrits autrement, fusion par l'API d'Emby avec
    verrou des genres, sauvegarde au Journal et « Annuler », « Ignorer »."""
    client, tmp, imp, calls = env
    calls["items"]["L1"][0]["Genres"] = ["Drama", "Science Fiction"]
    calls["items"]["L1"].append({"Id": "11", "Type": "Movie", "Name": "Arrival", "Path": "/m/Arrival.mkv", "Genres": ["Drame", "Science-Fiction"],
                                 "LockedFields": ["Name"]})
    calls["items"]["L2"][0]["Genres"] = ["Drama", "science-fiction"]
    client.post("/api/scan")
    g = client.get("/api/genres").json()
    assert g["titles"] == 3
    pairs = [(p["src"], p["dst"]) for p in g["pairs"]]
    assert ("Drama", "Drame") in pairs and ("Science Fiction", "Science-Fiction") in pairs
    assert ("science-fiction", "Science-Fiction") in pairs  # même nom, autre casse
    assert ("Science-Fiction", "Science Fiction") not in pairs  # jamais dans les deux sens
    assert {x["name"]: (x["count"], x["dup"]) for x in g["genres"]}["Drama"] == (2, True)
    assert client.post("/api/genres/merge", json={"src": "Drame", "dst": "Drame"}).status_code == 400
    r = client.post("/api/genres/merge", json={"src": "Drama", "dst": "Drame"}).json()
    assert r == {"ok": True, "changed": 2, "failed": []}
    assert client.get("/api/genres/progress").json() == {"running": False, "src": "Drama", "dst": "Drame", "done": 2, "total": 2}
    assert calls["saved"]["10"]["Genres"] == ["Drame", "Science Fiction"] and "Genres" in calls["saved"]["10"]["LockedFields"]
    assert calls["saved"]["10"]["GenreItems"] == [{"Name": "Drame"}, {"Name": "Science Fiction"}]
    assert "11" not in calls["saved"]  # Arrival avait déjà « Drame » seul : pas réécrit
    assert {x["name"]: x["count"] for x in client.get("/api/genres").json()["genres"]}["Drame"] == 3  # base locale à jour
    j = [e for e in client.get("/api/journal?days=1").json() if e["kind"] == "genres"]
    assert j[0]["detail"]["count"] == 2 and j[0]["can_undo"]
    assert client.post(f"/api/journal/{j[0]['id'][1:]}/undo").json()["ok"]  # Annuler : genres et verrous d'avant
    assert calls["saved"]["10"]["Genres"] == ["Drama", "Science Fiction"] and "Genres" not in calls["saved"]["10"]["LockedFields"]
    assert ("Drama", "Drame") in [(p["src"], p["dst"]) for p in client.get("/api/genres").json()["pairs"]]
    client.post("/api/genres/ignore", json={"src": "Drama", "dst": "Drame"})
    assert ("Drama", "Drame") not in [(p["src"], p["dst"]) for p in client.get("/api/genres").json()["pairs"]]
    j = [e for e in client.get("/api/journal?days=1").json() if e["kind"] == "genres"]
    assert j[0]["action"] == "ignore" and j[0]["detail"] == {"src": "Drama", "dst": "Drame"}  # noté au Journal


def test_statistiques_maquette_7(env):
    """Statistiques (maquette 7) : séries complètes, incomplètes, partielles ; profil de qualité atteint ; ajouts par
    mois ; plus gros titres ; débit par résolution ; sous-titres français des titres en VO."""
    from app import arr, stats
    assert arr._health("radarr", {"hasFile": True, "movieFile": {"qualityCutoffNotMet": True}}) == {"file": True, "cutoff": True,
                                                                                              "avail": True, "mon": True}
    assert arr._health("radarr", {"isAvailable": False, "monitored": False})["avail"] is False  # manquants (évolution)
    sn = {"statistics": {"episodeCount": 20, "episodeFileCount": 10},
          "seasons": [{"seasonNumber": 0, "statistics": {"episodeCount": 3, "episodeFileCount": 0}},
                      {"seasonNumber": 1, "statistics": {"episodeCount": 10, "episodeFileCount": 10}},
                      {"seasonNumber": 2, "statistics": {"episodeCount": 10, "episodeFileCount": 0}}]}
    assert arr._health("sonarr", sn) == {"aired": 20, "have": 10, "gone": 1}  # les bonus (saison 0) ne comptent pas
    db.meta_set("arr_health", {
        "radarr": {"items": {"1": {"file": True, "cutoff": False}, "2": {"file": True, "cutoff": True}, "3": {"file": False, "cutoff": False}}, "cutoff": 1},
        "sonarr": {"items": {"7": {"aired": 10, "have": 10, "gone": 0}, "8": {"aired": 10, "have": 8, "gone": 0},
                             "9": {"aired": 20, "have": 10, "gone": 1}}, "cutoff": 5}})
    month = time.strftime("%Y-%m")
    row = {"type": "Movie", "size": None, "res": None, "langs": None, "kbps": None, "frsub": None, "added": "", "name": "", "year": None, "arr": None}
    rows = [{**row, "id": "a", "arr": ["radarr", 1], "size": 9e9, "res": "4K", "kbps": 40000, "langs": "VO", "frsub": True, "added": month, "name": "A"},
            {**row, "id": "b", "arr": ["radarr", 2], "size": 3e9, "res": "4K", "kbps": 20000, "langs": "VO", "frsub": False, "name": "B"},
            {**row, "id": "c", "arr": ["radarr", 3], "res": "1080p", "kbps": 8000, "langs": "VF", "frsub": False},
            *({**row, "id": f"s{k}", "type": "Series", "arr": ["sonarr", k]} for k in (7, 8, 9))]
    m = stats.more(rows)
    assert m["series"] == {"full": 1, "some": 1, "gone": 1}
    assert m["profile"] == {"films": {"met": 1, "below": 1}, "episodes": {"met": 23, "below": 5}}
    assert len(m["added"]) == 12 and m["added"][-1] == {"month": month, "n": 1, "size": 9e9}  # taille ajoutée : choix Titres / Taille
    assert [b["id"] for b in m["biggest"]] == ["a", "b"]
    assert m["bitrate"] == [{"res": "4K", "kbps": 30000, "n": 2}, {"res": "1080p", "kbps": 8000, "n": 1}]
    assert m["frsub"] == {"with": 1, "without": 1}  # « c » est en VF : pas compté


def test_vignette_episodes_presents_sur_sortis(env, monkeypatch):
    """Vignette d'une série (choix B du 27 décembre 2026) : épisodes présents sur sortis d'après Sonarr ; sans Sonarr
    ni épisode sorti, rien."""
    from app import catalog, tags
    page = [{"id": "s1", "type": "Series"}, {"id": "s2", "type": "Series"}, {"id": "m1", "type": "Movie"}]
    monkeypatch.setattr(tags, "index", lambda by: {"s1": {"all": [["sonarr", 7, []]]}, "s2": {"all": [["sonarr", 8, []]]}})
    db.meta_set("arr_health", {"sonarr": {"items": {"7": {"aired": 28, "have": 15, "gone": 0}, "8": {"aired": 0, "have": 0, "gone": 0}}}})
    catalog._season_badges(page, {})
    assert page[0]["eps"] == [15, 28] and "eps" not in page[1] and "eps" not in page[2]
