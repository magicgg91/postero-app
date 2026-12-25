"""File : un téléchargement que seul le client connaît (en partage) retrouve sa fiche par son nom (retour du 26 décembre 2026)."""
from app import activity


def test_by_name(monkeypatch):
    items = {
        "m1": {"id": "m1", "type": "Movie", "name": "1917", "year": 2019, "tmdb": 530915},
        "m2": {"id": "m2", "type": "Movie", "name": "Spider-Man: No Way Home", "year": 2021},
        "m3": {"id": "m3", "type": "Movie", "name": "Amélie", "year": 2001},
        "s1": {"id": "s1", "type": "Series", "name": "9-1-1: Nashville", "year": 2025},
        "s2": {"id": "s2", "type": "Series", "name": "Doctor Who", "year": 2005},
        "s3": {"id": "s3", "type": "Series", "name": "Doctor Who", "year": 1963},
    }
    monkeypatch.setattr(activity, "_by_id", lambda: items)
    idx = activity._index()
    f = activity._by_name
    assert f("1917.2019.MULTi.1080p.BluRay.x264-AiRLiNE", idx) == "m1"
    assert f("Spider-Man.No.Way.Home.2021.2160p.WEB-DL", idx) == "m2"
    assert f("Amelie.2001.FRENCH.1080p", idx) == "m3"
    assert f("1917 (2020) 1080p", idx) == "m1"  # un an d'écart
    assert f("9-1-1.Nashville.S02E01.1080p.WEB.h264", idx) == "s1"
    assert f("Doctor.Who.2005.S01.1080p", idx) == "s2"
    assert f("Inconnu.2010.1080p", idx) is None
    assert f("sans-annee", idx) is None
