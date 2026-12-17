"""Ressemblance des affiches proposées avec l'affiche actuelle du titre (similar.py) : empreinte, référence, fiche,
lot."""
import io

import httpx
import pytest
from PIL import Image, ImageDraw

from app import config, db, similar
from app.catalog import _by_id
from app.posters import _save_thumb, _thumb_path
from app.routes import lot as r_lot
from test_api import _jpeg, env  # noqa: F401  (fixture : faux serveur Emby, qui montre une affiche bleue)


def _poster(top, bottom, sun=None) -> bytes:
    im = Image.new("RGB", (200, 300))
    d = ImageDraw.Draw(im)
    for y in range(300):
        t = y / 300
        d.line([(0, y), (200, y)], fill=tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3)))
    if sun:
        d.ellipse([70, 60, 130, 120], fill=sun)
    d.rectangle([40, 260, 160, 270], fill=(235, 235, 235))
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


DARK = [_poster((10, 30, 38), (4, 10, 14), (230, 140, 60)), _poster((30, 22, 16), (8, 6, 6), (240, 160, 70)),
        _poster((12, 26, 44), (5, 8, 16)), _poster((20, 36, 34), (6, 12, 12), (200, 120, 50)),
        _poster((36, 20, 20), (10, 6, 8))]
CAND_DARK = _poster((14, 32, 40), (5, 9, 14), (235, 150, 70))
CAND_BRIGHT = _poster((255, 215, 40), (250, 170, 20), (30, 120, 220))


def _retouch(data: bytes) -> bytes:
    """Comme une affiche posée : cadre, dégradé sombre en bas, titre."""
    im = Image.open(io.BytesIO(data)).convert("RGB")
    w, h = im.size
    shade = Image.linear_gradient("L").resize((w, h)).point(lambda v: int(v * .85) if v > 140 else 0)
    im = Image.composite(Image.new("RGB", (w, h)), im, shade)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w - 1, h - 1], outline=(230, 230, 230), width=8)
    d.rectangle([30, 250, 170, 262], fill=(250, 250, 250))
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


def _small(data: bytes) -> bytes:
    """La miniature w92 de TMDB : même image, plus petite."""
    b = io.BytesIO()
    Image.open(io.BytesIO(data)).resize((92, 138)).save(b, "JPEG", quality=70)
    return b.getvalue()


BLUE = _jpeg()  # l'affiche actuelle chez le faux serveur Emby


@pytest.fixture(autouse=True)
def _fresh():
    """La base des tests est commune à tous : ni journal, ni suivi, ni empreintes d'un autre essai."""
    import sqlite3
    similar._mem.clear()
    try:
        with db.conn() as c:
            for t in ("history", "poster_watch", "poster_sig"):
                c.execute(f"DELETE FROM {t}")
    except sqlite3.OperationalError:  # base pas encore créée
        pass


def test_empreinte_et_score():
    refs = [similar.signature(b) for b in DARK]
    assert len({len(s) for s in refs}) == 1
    assert similar.score(refs[0], refs[0]) == 100
    assert similar.score(similar.signature(CAND_DARK), refs[0]) > 70
    assert similar.score(similar.signature(CAND_BRIGHT), refs[0]) < 15  # opposées : presque rien
    assert similar.distance(refs[0], [0.1] * 48) == 1  # empreinte d'une ancienne forme : sans rapport


def test_meme_image_plus_petite_ou_retouchee():
    """La même image en petit (w92 de TMDB) : 95 % au moins. L'affiche retouchée (dégradé, cadre, titre) en est
    plus loin : d'où l'image d'origine d'une affiche posée par Postero comme référence."""
    ref = similar.signature(CAND_BRIGHT)
    assert similar.score(similar.signature(_small(CAND_BRIGHT)), ref) >= 95
    assert similar.score(similar.signature(_small(CAND_BRIGHT)), similar.signature(_retouch(CAND_BRIGHT))) < 80
    assert similar.score(similar.signature(_poster((40, 160, 60), (10, 60, 20), (250, 250, 250))), ref) < 50


def _pose(item_id: str, data: bytes, source="manual:x.jpg") -> int:
    hid = db.add_history(item_id, item_id, source, "file", {})
    assert _save_thumb(db.get_history(hid), "after", data)
    return hid


def _fake_tmdb(monkeypatch, fetched: list):
    """Petites images TMDB : /blue.jpg (comme l'affiche actuelle), /dark.jpg, sinon jaune."""
    def get(url, **kw):
        fetched.append(str(url))
        u = str(url)
        body = BLUE if "blue" in u else CAND_DARK if "dark" in u else _small(CAND_BRIGHT)
        return httpx.Response(200, content=body, request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", get)


def test_fiche_compare_a_l_affiche_du_serveur(env, monkeypatch):  # noqa: F811
    client, tmp, imp, calls = env
    calls["items"]["L2"][0]["ImageTags"] = {"Primary": "s"}  # la série a une affiche, pas sa saison
    client.post("/api/scan")
    fetched = []
    _fake_tmdb(monkeypatch, fetched)
    body = {"cands": [{"source": "tmdb", "ref": "/dark.jpg"}, {"source": "tmdb", "ref": "/blue.jpg"},
                      {"source": "tmdb", "ref": "../etc/passwd"}]}
    r = client.post("/api/items/10/similar", json=body).json()
    assert r["scope"] == "current" and set(r["scores"]) == {"/dark.jpg", "/blue.jpg"}
    assert r["scores"]["/blue.jpg"] >= 95 > 30 > r["scores"]["/dark.jpg"]
    assert all(u.startswith("https://image.tmdb.org/t/p/w92/") for u in fetched) and len(fetched) == 2
    assert db.sig_get([f"{similar.SIG_VERSION}:cur:10:t"])  # gardée tant que l'étiquette de l'image ne change pas
    similar._mem.clear()  # empreintes gardées dans la base : aucune nouvelle lecture
    assert client.post("/api/items/10/similar", json=body).json()["scores"] == r["scores"] and len(fetched) == 2
    assert client.post("/api/items/21/similar", json=body).json()["scope"] == "series"  # saison sans affiche
    calls["items"]["L2"][0].pop("ImageTags")
    client.post("/api/scan")
    assert client.post("/api/items/21/similar", json=body).json() == {"scope": "none", "scores": {}}
    assert client.post("/api/items/nope/similar", json=body).status_code == 404
    assert client.post("/api/items/10/similar", json={"cands": [{"source": "tpdb", "ref": "1"}]}).status_code == 422


def test_affiche_posee_par_postero_image_d_origine(env, monkeypatch):  # noqa: F811
    """Posée par Postero : l'image d'origine, sans retouches. TMDB : la même petite image que la proposition (lue
    une fois) ; sinon la miniature d'origine gardée à la pose, puis la miniature « après » (ThePosterDB n'est pas
    relu). Remplacée par le serveur depuis : l'image du serveur."""
    env[0].post("/api/scan")
    fetched = []
    _fake_tmdb(monkeypatch, fetched)
    cfg, by_id = config.load(), _by_id()
    it = by_id["10"]
    hid = _pose("10", _retouch(CAND_BRIGHT), source="tmdb:/same.jpg")
    r = similar.rank(it, by_id, [("tmdb", "/same.jpg"), ("tmdb", "/blue.jpg")], cfg)
    assert r["scores"]["/same.jpg"] == 100 and r["scores"]["/blue.jpg"] < 20
    assert fetched == ["https://image.tmdb.org/t/p/w92/same.jpg", "https://image.tmdb.org/t/p/w92/blue.jpg"]
    db.watch_set("10", hid, "t", "t2", "replaced")  # « À reposer » : le serveur montre autre chose
    assert similar.rank(it, by_id, [("tmdb", "/blue.jpg")], cfg)["scores"]["/blue.jpg"] >= 95
    thumb = lambda h, w: similar.signature(_thumb_path(db.get_history(h), w).read_bytes())  # noqa: E731
    h2 = _pose("10", _retouch(DARK[0]), source="import:a.jpg")
    assert _save_thumb(db.get_history(h2), "source", DARK[0])
    assert similar.reference(it, by_id, cfg)["sig"] == thumb(h2, "source")
    h3 = _pose("10", _retouch(DARK[1]), source="tpdb:1")
    assert similar.reference(it, by_id, cfg)["sig"] == thumb(h3, "after")


def test_pose_garde_l_image_d_origine(env):  # noqa: F811
    client, tmp, imp, calls = env
    client.post("/api/scan")
    (imp / "Dune (2021).jpg").write_bytes(DARK[0])
    client.post("/api/import/rescan")
    style = {"frame": {"on": True, "width": 6, "color": "#ffffff"}}
    hid = client.post("/api/apply", json={"item_id": "10", "source": {"kind": "import", "ref": "Dune (2021).jpg"},
                                          "style": style, "dry_run": False, "mode": "file"}).json()["history_id"]
    h = db.get_history(hid)
    assert _thumb_path(h, "source").is_file() and _thumb_path(h, "after").is_file()
    by_id = _by_id()
    assert similar.reference(by_id["10"], by_id, config.load())["sig"] == similar.signature(
        _thumb_path(h, "source").read_bytes())


def test_reglage_ressemblance_accepte(env):  # noqa: F811
    client = env[0]
    client.put("/api/settings", json={"tmdb_sort": "similar"})
    assert client.get("/api/settings").json()["tmdb_sort"] == "similar"


def test_lot_la_plus_proche_de_l_actuelle(env, monkeypatch):  # noqa: F811
    env[0].post("/api/scan")
    _fake_tmdb(monkeypatch, [])
    cands = [{"source": "tmdb", "ref": "/dark.jpg", "lang": "null"}, {"source": "tmdb", "ref": "/blue.jpg", "lang": "null"},
             {"source": "tmdb", "ref": "/fr.jpg", "lang": "fr"}]
    by_id = _by_id()
    r_lot._lot_similar(by_id["10"], by_id, cands, config.load())
    assert [c["ref"] for c in cands] == ["/blue.jpg", "/dark.jpg", "/fr.jpg"]  # seulement dans la première langue
    assert cands[0]["sim"] > cands[1]["sim"] and "sim" not in cands[2]
