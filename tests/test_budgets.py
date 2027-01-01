"""Budgets de performance (audit du 27 décembre 2026) : la CI échoue si un fichier servi grossit au-delà de son budget,
ou si une route clé, sur une médiathèque de 4 200 titres, dépasse son temps ou son nombre de connexions SQLite.
Les temps sont larges (machines de CI plus lentes que le banc) : ils attrapent une régression d'ordre de grandeur,
comme un cache qui ne sert plus ; les mesures fines se refont avec les commandes de PERF_REPORT.md."""
import gzip
import sqlite3
import time
from pathlib import Path

import pytest

from app import db
from test_api import env  # noqa: F401  (fixture : faux serveur Emby, client connecté)

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
# Octets compressés (gzip -9) des sources ; l'image les sert réduits par esbuild (app.js 132 Ko, style.css 42 Ko).
# Relevés le 29 décembre 2026 (Réglages › Recommandations, règles créées, Remplacer) : 200 000 et 62 000 avant ; servi
# réduit et découpé, le noyau d'app.js ne grossit que de 0,65 Ko, le reste va dans les fichiers de Réglages et d'Activité.
# 1er janvier 2027 (sélection dans la File) : 206 000 et 63 500 avant ; le code va dans le fichier d'Activité.
# 1er janvier 2027 (menu replié en bandeau d'icônes) : style.css 64 000 avant.
ASSET_BUDGETS = {"app.js": 208_000, "style.css": 64_500, "index.html": 24_000, "boot.js": 2_000}
TITLES = 4200
# Temps au plus (ms) et connexions SQLite au plus, par route, liste déjà calculée (sauf « froid »).
ROUTE_BUDGETS = {
    "/api/items?status=all&limit=60&offset=0 (froid)": (1500, None),  # mesuré sur le banc : 218 ms, 43 connexions
    "/api/items?status=all&limit=60&offset=60": (150, 30),  # 23 ms, 19 connexions
    "/api/boot": (400, 50),  # 52 ms, 34 connexions
    "/api/home": (300, 30),  # 29 ms, 20 connexions
}


@pytest.mark.parametrize("name", sorted(ASSET_BUDGETS))
def test_asset_size_budget(name):
    size = len(gzip.compress((STATIC / name).read_bytes(), 9))
    assert size <= ASSET_BUDGETS[name], f"{name} : {size} octets compressés, budget {ASSET_BUDGETS[name]}"


def _library(n: int) -> list[dict]:
    rows, i = [], 0
    while len(rows) < n:
        i += 1
        if i % 6:
            rows.append({"id": f"m{i}", "type": "Movie", "name": f"Film {i}", "original": f"Film {i}", "year": 1960 + i % 65,
                         "path": f"/media/films/Film {i} ({1960 + i % 65})/Film {i}.mkv", "tmdb": i, "parent_id": None,
                         "idx": None, "library": "Films", "series_name": None, "has_primary": i % 7 != 0,
                         "genres": "Drame|Comédie" if i % 2 else "Action"})
        else:
            rows.append({"id": f"s{i}", "type": "Series", "name": f"Série {i}", "original": f"Série {i}", "year": 2000 + i % 25,
                         "path": f"/media/series/Série {i}", "tmdb": 100000 + i, "parent_id": None, "idx": None,
                         "library": "Séries", "series_name": None, "has_primary": True, "genres": "Drame"})
            for s in (1, 2, 3, 4):
                rows.append({"id": f"s{i}-{s}", "type": "Season", "name": f"Saison {s}", "original": "", "year": None,
                             "path": f"/media/series/Série {i}/Season {s}", "tmdb": None, "parent_id": f"s{i}", "idx": s,
                             "library": "Séries", "series_name": f"Série {i}", "has_primary": s != 4})
    return rows[:n]


def test_route_budgets(env, monkeypatch):  # noqa: F811
    client, *_ = env
    db.replace_items(_library(TITLES))
    opened = [0]
    real = sqlite3.connect

    def counted(*a, **k):
        opened[0] += 1
        return real(*a, **k)

    monkeypatch.setattr(sqlite3, "connect", counted)
    over = []
    for name, (ms_max, conns_max) in ROUTE_BUDGETS.items():
        route = name.split(" ")[0]
        if "(froid)" not in name:
            client.get(route)  # liste calculée, caches remplis
        opened[0] = 0
        t0 = time.perf_counter()
        r = client.get(route)
        ms = (time.perf_counter() - t0) * 1000
        assert r.status_code == 200, (route, r.status_code)
        print(f"{name} : {ms:.0f} ms, {opened[0]} connexions SQLite")  # visible avec pytest -s
        if ms > ms_max or (conns_max is not None and opened[0] > conns_max):
            over.append(f"{name} : {ms:.0f} ms (budget {ms_max}), {opened[0]} connexions (budget {conns_max})")
    assert not over, "budgets dépassés : " + " ; ".join(over)
