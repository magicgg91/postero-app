"""Ressemblance des affiches proposées avec celles déjà posées (similar.py) : empreinte, références, fiche, lot."""
import io

import httpx
from PIL import Image, ImageDraw

from app import db, similar
from app.posters import _save_thumb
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


def test_empreinte_et_score():
    refs = [similar.signature(b) for b in DARK]
    assert all(len(s) == 48 for s in refs)
    assert similar.score(refs[0], refs[:1]) == 100
    dark, bright = similar.score(similar.signature(CAND_DARK), refs), similar.score(similar.signature(CAND_BRIGHT), refs)
    assert dark > 70 > 30 > bright
    assert similar.score(refs[0], []) == 0


def _pose(item_id: str, data: bytes, restored=False) -> int:
    hid = db.add_history(item_id, item_id, "tmdb:/x.jpg", "file", {})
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
