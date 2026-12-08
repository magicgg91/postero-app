"""Test de bout en bout contre un faux serveur Emby (httpx.MockTransport)."""
import base64
import io
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import config, main, tpdb  # noqa: E402
from app.emby import Emby  # noqa: E402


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
    calls = {"posts": [], "refresh": []}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/emby/Library/VirtualFolders":
            return httpx.Response(200, json=[{"Name": "Films", "CollectionType": "movies", "ItemId": "L1"},
                                             {"Name": "Séries", "CollectionType": "tvshows", "ItemId": "L2"}])
        if path == "/emby/Items":
            rows = items[req.url.params["ParentId"]]
            return httpx.Response(200, json={"Items": rows, "TotalRecordCount": len(rows)})
        if path.startswith("/emby/Items/") and path.endswith("/Images/Primary"):
            if req.method == "POST":
                calls["posts"].append((path, req.headers.get("content-type"), req.content))
                return httpx.Response(204)
            return httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"})
        if path.endswith("/Refresh"):
            calls["refresh"].append(path)
            return httpx.Response(204)
        return httpx.Response(404)

    monkeypatch.setattr(main, "make_emby", lambda cfg=None: Emby("http://emby:8096", "key", transport=httpx.MockTransport(handler)))
    imp = tmp_path / "import"
    imp.mkdir()
    with TestClient(main.app) as client:
        client.put("/api/settings", json={"dry_run": False, "write_mode": "both", "import_dir": str(imp), "emby_url": "http://emby:8096", "emby_key": "key"})
        yield client, tmp_path, imp, calls


def test_full_flow(env):
    client, tmp, imp, calls = env
    assert client.post("/api/scan").json()["total"] == 3
    assert client.get("/api/items?status=all").json()["total"] == 3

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

    client.post(f"/api/history/{done['history_id']}/restore")
    assert not target.exists()
    assert client.get("/api/history").json()[0]["restored"] == 1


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
    seen = []

    def handler(req):
        seen.append(str(req.url))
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
    client.put("/api/settings", json={"tpdb_enabled": True})

    r = client.get("/api/items/10/tpdb").json()
    # Dune (1984) écarté (mauvaise année) ; l'affiche du profil réglé passe en tête ; identifiants d'affiche
    assert [(x["id"], x["user"], x["mine"]) for x in r["results"]] == [(555, "RedHeadJedi", True), (554, "deArt", False)]
    assert r["results"][0]["thumb"].startswith("https://images.theposterdb.com/")
    assert r["title"] == {"name": "Dune", "year": 2021, "url": "https://theposterdb.com/posters/42710"}
    # deux requêtes : la recherche (section films) puis la page du titre
    assert not r["cached"] and len(seen) == 2
    assert "/search?term=Dune&section=movies" in seen[0] and seen[1].endswith("/posters/42710")
    assert client.get("/api/items/10/tpdb").json()["cached"] and len(seen) == 2  # pas de nouvelle requête
    assert client.get("/api/tpdb/image/555?w=100").headers["content-type"] == "image/jpeg"

    r = client.get("/api/tpdb/image/999")  # 429 -> pause d'une heure
    assert r.status_code == 400
    n = len(seen)
    assert "pause" in client.get("/api/items/10/tpdb?refresh=true").json()["error"] and len(seen) == n
    tpdb.PAUSE["until"] = 0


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
        assert c["all"] == 3 and c["ignored"] >= 1 and c["todo"] + c["done"] + c["ignored"] == 3
        assert c["redhead"] <= c["todo"] and d["total"] == c["todo"]
        # par bibliothèque, avec le statut choisi : Severance (ignorée) ne compte pas dans « à traiter »
        assert sum(d["lib_counts"].values()) == c["todo"] and d["lib_counts"].get("Séries", 0) <= 1
        d = client.get("/api/items?status=all&library=Films").json()
        assert d["counts"]["all"] == 1 and d["lib_counts"] == {"Films": 1, "Séries": 2}
        d = client.get("/api/items?status=all&type=Series").json()
        assert d["counts"]["all"] == 1 and d["lib_counts"] == {"Séries": 1}
    finally:
        client.post("/api/items/20/decision", json={"status": "todo"})


def test_item_neighbors_follow_filters_and_keep_current(env):
    client, *_ = env
    client.post("/api/scan")
    # ordre de la grille : Dune (film), puis Severance et sa saison
    d = client.get("/api/items/20/neighbors?status=all").json()
    assert (d["prev"]["id"], d["next"]["id"], d["position"], d["total"]) == ("10", "21", 2, 3)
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
    ids = lambda: [i["id"] for i in client.get("/api/items?status=all").json()["items"]]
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
    # sans affiche dans Emby : Severance et sa saison (Dune a une image principale)
    assert ids("missing=true") == ["20", "21"]
    assert client.get("/api/items?status=all").json()["counts"]["missing"] == 2
    # tris : année récente (la saison prend l'année de sa série), année ancienne, ajout récent
    assert ids("sort=year") == ["20", "21", "10"]
    assert ids("sort=year_asc") == ["10", "20", "21"]
    with db.conn() as c:
        c.execute("UPDATE items SET added = CASE id WHEN '10' THEN '2026-12-01T10:00:00Z' WHEN '21' THEN '2026-11-01T10:00:00Z' ELSE '2020-01-01T00:00:00Z' END")
    assert ids("sort=added") == ["10", "21", "20"]
    assert client.get("/api/items/21/neighbors?status=all&sort=added").json()["prev"]["id"] == "10"
    # nouveaux : apparus depuis moins de 7 jours ; un titre déjà connu garde sa date au scan suivant
    with db.conn() as c:
        c.execute("UPDATE items SET first_seen = 0")
        c.execute("UPDATE items SET first_seen = ? WHERE id = '20'", (time.time() - 3600,))
    assert ids("new=true") == ["20"]
    d = client.get("/api/items?status=all").json()
    assert d["counts"]["new"] == 1 and [i["new"] for i in d["items"]] == [False, True, False]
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
        main.AUTO.stop.set()  # la boucle de fond ne doit pas interférer avec le test
        client.put("/api/settings", json={"scan_every": 6})
        db.meta_set("last_scan", time.time() - 7 * 3600)
        db.meta_set("auto_scan_try", None)
        assert main.AUTO.run_once() is True  # dû : scan lancé
        s = client.get("/api/settings").json()["scan"]
        assert s["last"] > time.time() - 60 and s["auto_error"] is None and s["next"] > time.time() + 5 * 3600
        assert main.AUTO.run_once() is False  # pas encore dû
        db.meta_set("last_scan", time.time() - 7 * 3600)

        def down(cfg=None):
            raise ValueError("Emby injoignable")
        monkeypatch.setattr(main, "make_emby", down)
        assert main.AUTO.run_once() is False
        assert client.get("/api/settings").json()["scan"]["auto_error"]["message"] == "Emby injoignable"
        assert main.AUTO.run_once() is False  # pas de nouvel essai avant la prochaine échéance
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

    with main.db.conn() as c:  # la base est partagée entre les tests : journal vide pour ce titre
        c.execute("DELETE FROM history")
    original = jpeg((0, 200, 0))
    target.write_bytes(original)  # l'affiche d'avant Postero, à côté du film
    hids = []
    for n, rgb in enumerate([(200, 0, 0), (0, 0, 200), (200, 200, 0)]):
        (imp / f"v{n}.jpg").write_bytes(jpeg(rgb))
        client.post("/api/import/rescan")
        hids.append(client.post("/api/apply", json={"item_id": "10", "mode": "both", "dry_run": False, "style": None,
                                                   "source": {"kind": "import", "ref": f"v{n}.jpg"}}).json()["history_id"])
    with main.db.conn() as c:  # les trois écritures datent de 100 jours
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
    (tmp_path / "settings.json").write_text('{"tmdb_languages": "fr,en,null"}')
    assert _config.load()["tmdb_languages"] == "null,fr,en"  # ancienne valeur par défaut
    (tmp_path / "settings.json").write_text('{"tmdb_languages": "en,fr"}')
    assert _config.load()["tmdb_languages"] == "en,fr"  # un choix personnel est gardé
    assert _config.save({"tmdb_languages": "de, null"})["tmdb_languages"] == "de,null"
