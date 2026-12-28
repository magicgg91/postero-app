"""Évolution de la médiathèque (carte du 28 décembre 2026) : indicateurs gardés dans chaque relevé du jour."""
from app import stats


def _r(i, t="Movie", size=10, **kw):
    base = {"id": str(i), "type": t, "size": size, "files": 1, "res": "1080p", "hdr": "SDR", "vcodec": "H.264", "acodec": "AC3",
            "ch": "2.0", "atmos": False, "langs": "VO", "frsub": False, "fit": "ok", "score": 50, "level": "3", "quality": {"recs": []}}
    return {**base, **kw}


def test_indicateurs_du_releve():
    rows = [_r(1, res="4K", hdr="Dolby Vision", vcodec="H.265", atmos=True, langs="MULTI", frsub=True, score=90, level="5", size=40),
            _r(2, ch="5.1", langs="VF", fit="over", score=20, level="1", quality={"recs": [{"type": "space"}, {"type": "quality"}]}),
            _r(3, res=None, hdr=None, vcodec=None, acodec=None, ch=None, langs=None, frsub=None, score=None, level="none", quality=None),
            _r(4, "Series", size=30, files=3, quality={"recs": [{"type": "languages"}]})]
    health = {"radarr": {"items": {"1": {"file": True}, "2": {"file": False, "avail": True, "mon": True},
                                   "3": {"file": False, "avail": False, "mon": True}, "4": {"file": False}}},
              "sonarr-2": {"items": {"9": {"aired": 10, "have": 8}, "8": {"aired": 5, "have": 5}}}}
    d = stats.indicators(rows, health, "all", {"3", "4"})
    assert d["known"] == {"n": 3, "size": 80}
    assert d["uhd"] == {"n": 1, "size": 40} and d["hdr"]["n"] == 1 and d["hevc"]["n"] == 1
    assert d["snd"]["n"] == 2 and d["sndk"]["n"] == 3  # Atmos, 5.1 ; sur les titres dont le son est connu
    assert d["vf"]["n"] == 2 and d["langk"]["n"] == 3 and d["frsub"]["n"] == 1 and d["subk"]["n"] == 3
    assert d["over"] == {"n": 1, "size": 10}
    assert d["reco"] == {"count": 3, "by": {"space": 1, "quality": 1, "languages": 1}, "n": 2, "size": 40}
    assert d["score"] == {"avg": 53.3, "scored": 3, "weak": 1, "mid": 1, "good": 1}
    assert d["avg"] == {"movie": 20, "episode": 10}
    assert d["todo"] == 2
    assert d["missing"] == 3  # film 2 (suivi, sorti), film 4 (ancien relevé sans « avail ») et la série incomplète
    assert stats.indicators(rows, health, "Movie", set())["missing"] == 2
    assert stats.indicators(rows, health, "Series", set())["missing"] == 1
    empty = stats.indicators([], {}, "all", set())
    assert empty["score"]["avg"] is None and empty["avg"] == {"movie": None, "episode": None}


def test_barre_de_l_evolution_filtre():
    """Retour du 28 décembre 2026 : une barre touchée (jour ou mois) filtre les autres graphiques ; sa série garde ses voisines."""
    rows = [_r(1, added_day="2026-12-02", posted=["2026-12-05"]), _r(2, added_day="2026-12-02", posted=[]),
            _r(3, added_day="2026-11-20", posted=["2026-12-05", "2026-11-21"]), _r(4, added_day="", posted=[])]
    assert [r["id"] for r in stats._filtered(rows, {"added": ["2026-12-02"]})] == ["1", "2"]
    assert [r["id"] for r in stats._filtered(rows, {"added": ["2026-11"]})] == ["3"]
    assert [r["id"] for r in stats._filtered(rows, {"posted": ["2026-12-05"]})] == ["1", "3"]
    f = stats.flows(rows, {"added": ["2026-12-02"]})
    assert f["added"] == {"2026-12-02": 2, "2026-11-20": 1}  # la série filtrée garde toutes ses barres
    assert f["posted"] == {"2026-12-05": 1}  # l'autre suit le filtre
    assert stats.flows(rows)["posted"] == {"2026-12-05": 2, "2026-11-21": 1}
