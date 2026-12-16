"""Ressemblance des affiches proposées avec celles déjà posées (similar.py) : empreinte, références, fiche, lot."""
import io

import httpx
from PIL import Image, ImageDraw

from app import db, similar
from app.posters import _save_thumb, _thumb_path
from app.routes import lot as r_lot
from test_api import env  # noqa: F401  (fixture : faux serveur Emby)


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


def test_empreinte_et_score():
    refs = [similar.signature(b) for b in DARK]
    assert len({len(s) for s in refs}) == 1
    assert similar.score(refs[0], refs[:1]) == 100
    dark, bright = similar.score(similar.signature(CAND_DARK), refs), similar.score(similar.signature(CAND_BRIGHT), refs)
    assert dark > 70 and bright < 15  # opposées : presque rien
    assert similar.score(refs[0], []) == 0
    assert similar.distance(refs[0], [0.1] * 48) == 1  # empreinte d'une ancienne forme : sans rapport


def test_meme_image_reconnue_parmi_d_autres():
    """Une proposition identique à une affiche posée : près de 100 %, même entourée d'affiches différentes
    (la référence la plus proche compte) et même plus petite. L'affiche retouchée (dégradé, cadre, titre) en
    est loin : d'où l'image d'origine comme référence."""
    refs = [similar.signature(b) for b in [CAND_BRIGHT, DARK[2], DARK[4]]]
    assert similar.score(similar.signature(_small(CAND_BRIGHT)), refs) >= 95
    assert similar.score(similar.signature(_small(CAND_BRIGHT)), [similar.signature(_retouch(CAND_BRIGHT))]) < 80
    other = _poster((40, 160, 60), (10, 60, 20), (250, 250, 250))
    assert similar.score(similar.signature(other), refs) < 50


def _pose(item_id: str, data: bytes, restored=False, source="manual:x.jpg") -> int:
    hid = db.add_history(item_id, item_id, source, "file", {})
    assert _save_thumb(db.get_history(hid), "after", data)
    if restored:
        with db.conn() as c:
            c.execute("UPDATE history SET restored=1 WHERE id=?", (hid,))
    return hid


def _items():
    by_id = {f"m{i}": {"id": f"m{i}", "type": "Movie", "library": "Films"} for i in range(7)}
    by_id |= {f"a{i}": {"id": f"a{i}", "type": "Movie", "library": "Anim"} for i in range(3)}
    by_id |= {"s": {"id": "s", "type": "Series", "library": "Séries"},
              "s1": {"id": "s1", "type": "Season", "library": "Séries", "parent_id": "s"},
              "s2": {"id": "s2", "type": "Season", "library": "Séries", "parent_id": "s"},
              "t": {"id": "t", "type": "Series", "library": "Séries"}}
    return by_id


def test_references_par_mediatheque_serie_ou_toutes(env):  # noqa: F811
    by_id = _items()
    for i in range(6):
        _pose(f"m{i}", DARK[i % 5])
    _pose("m6", CAND_BRIGHT, restored=True)  # annulée : pas une référence
    _pose("a0", DARK[0])
    _pose("s", DARK[1])
    _pose("t", DARK[2])
    r = similar.references(by_id["m0"], by_id)
    assert r["scope"] == "library" and len(r["refs"]) == 5  # m1…m5, sans le titre lui-même ni l'annulée
    r = similar.references(by_id["a1"], by_id)  # une seule dans Anim : toutes les médiathèques
    assert r["scope"] == "all" and len(r["refs"]) == 9
    r = similar.references(by_id["s1"], by_id)  # saison : la série (et ses saisons)
    assert r["scope"] == "series" and len(r["refs"]) == 1
    assert similar.references({"id": "x", "type": "Movie", "library": "Films"}, {})["scope"] == "none"


def test_references_image_d_origine(env, monkeypatch):  # noqa: F811
    """Référence : l'image d'origine, pas l'affiche retouchée. TMDB : la même petite image que la proposition
    (lue une seule fois) ; sinon la miniature d'origine gardée à la pose, puis l'affiche d'avant (Emby)."""
    by_id = _items()
    fetched = []

    def fake_get(url, **kw):
        fetched.append(str(url))
        return httpx.Response(200, content=_small(CAND_BRIGHT), request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", fake_get)
    h1 = _pose("m1", _retouch(CAND_BRIGHT), source="tmdb:/same.jpg")
    h2 = _pose("m2", _retouch(DARK[0]), source="import:a.jpg")
    assert _save_thumb(db.get_history(h2), "source", DARK[0])
    h3 = _pose("m3", _retouch(DARK[1]), source="emby:")
    assert _save_thumb(db.get_history(h3), "before", DARK[1])
    h4 = _pose("m4", _retouch(DARK[2]), source="tpdb:1")
    refs = dict(similar.references(by_id["m0"], by_id)["refs"])
    assert fetched == ["https://image.tmdb.org/t/p/w92/same.jpg"]
    thumb = lambda h, w: similar.signature(_thumb_path(db.get_history(h), w).read_bytes())  # noqa: E731
    assert refs[h2] == thumb(h2, "source") and refs[h3] == thumb(h3, "before")
    assert refs[h4] == thumb(h4, "after")  # ThePosterDB n'est pas relu : l'affiche posée
    r = similar.rank(by_id["m0"], by_id, [("tmdb", "/same.jpg"), ("tmdb", "/other.jpg")])
    assert r["scores"]["/same.jpg"] == 100 and r["near"][0] == h1
    assert len(fetched) == 2  # /same.jpg déjà lue pour la référence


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
    assert similar.references({"id": "x", "type": "Movie", "library": "Films"}, {"10": {"library": "Films"}},
                              )["refs"] == [(hid, similar.signature(_thumb_path(h, "source").read_bytes()))]


def test_fiche_classe_les_propositions_tmdb(env, monkeypatch):  # noqa: F811
    client = env[0]
    client.post("/api/scan")
    for i, data in enumerate(DARK[:3]):
        _pose(["20", "21", "20"][i], data)
    fetched = []
    real_get = httpx.get

    def fake_get(url, **kw):
        if "image.tmdb.org" not in str(url):
            return real_get(url, **kw)
        fetched.append(str(url))
        body = CAND_DARK if "dark" in str(url) else CAND_BRIGHT
        return httpx.Response(200, content=body, request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", fake_get)
    body = {"cands": [{"source": "tmdb", "ref": "/bright.jpg"}, {"source": "tmdb", "ref": "/dark.jpg"},
                      {"source": "tmdb", "ref": "../etc/passwd"}]}
    r = client.post("/api/items/10/similar", json=body).json()
    assert r["scope"] == "all" and r["count"] == 2  # la dernière affiche de 20 et celle de 21
    assert set(r["scores"]) == {"/bright.jpg", "/dark.jpg"} and r["scores"]["/dark.jpg"] > r["scores"]["/bright.jpg"]
    assert all(u.startswith("https://image.tmdb.org/t/p/w92/") for u in fetched) and len(fetched) == 2
    assert len(r["near"]) == 2
    similar._mem.clear()  # empreintes gardées dans la base : aucune nouvelle lecture
    assert client.post("/api/items/10/similar", json=body).json()["scores"] == r["scores"] and len(fetched) == 2
    assert client.post("/api/items/nope/similar", json=body).status_code == 404
    assert client.post("/api/items/10/similar", json={"cands": [{"source": "tpdb", "ref": "1"}]}).status_code == 422


def test_reglage_ressemblance_accepte(env):  # noqa: F811
    client = env[0]
    client.put("/api/settings", json={"tmdb_sort": "similar"})
    assert client.get("/api/settings").json()["tmdb_sort"] == "similar"


def test_lot_la_plus_ressemblante(env, monkeypatch):  # noqa: F811
    env[0].post("/api/scan")
    for i, data in enumerate(DARK[:3]):
        _pose(["20", "21", "20"][i], data)
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(
        200, content=CAND_DARK if "dark" in str(url) else CAND_BRIGHT, request=httpx.Request("GET", url)))
    cands = [{"source": "tmdb", "ref": "/bright.jpg", "lang": "null"}, {"source": "tmdb", "ref": "/dark.jpg", "lang": "null"},
             {"source": "tmdb", "ref": "/fr.jpg", "lang": "fr"}]
    from app.catalog import _by_id
    by_id = _by_id()
    refs_by = {}
    r_lot._lot_similar(by_id["10"], by_id, cands, db.active_poses(), refs_by)
    assert [c["ref"] for c in cands] == ["/dark.jpg", "/bright.jpg", "/fr.jpg"]  # seulement dans la première langue
    assert cands[0]["sim"] > cands[1]["sim"] and "sim" not in cands[2]
    assert list(refs_by) == ["Films"]  # références lues une fois par médiathèque
