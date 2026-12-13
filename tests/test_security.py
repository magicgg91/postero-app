"""Correctifs de l'audit de sécurité (décembre 2026) : chaque test reproduit le problème relevé."""
import io

import pytest
from PIL import Image

from app import db, manual, posters, render
from test_api import env  # noqa: F401  (fixture : faux serveur Emby)


def _tiff() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (300, 450), (200, 10, 10)).save(b, "TIFF")
    return b.getvalue()


def test_only_jpeg_png_webp_are_decoded():
    """Un fichier d'un autre format (ici TIFF) n'est jamais décodé, même renommé en .jpg (SEC-01)."""
    with pytest.raises(ValueError, match="lisible"):
        manual.check_image(_tiff())
    with pytest.raises(OSError):
        render.open_source(_tiff())


def test_import_image_refuses_other_formats(env):
    client, tmp, imp, calls = env
    (imp / "faux.jpg").write_bytes(_tiff())
    r = client.get("/api/import/image", params={"rel": "faux.jpg"})
    assert r.status_code == 400 and "JPEG" in r.json()["detail"]


def test_security_headers_everywhere(env):
    """SEC-07 : CSP, anti-cadre, nosniff… sur les pages, l'API et les erreurs ; jamais de HSTS (laissé au proxy)."""
    client = env[0]
    for path in ("/", "/api/items", "/api/nope", "/static/app.js"):
        h = client.get(path).headers
        assert "script-src 'self'" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert h["referrer-policy"] == "same-origin" and "camera=()" in h["permissions-policy"]
        assert "strict-transport-security" not in h
    assert "strict-transport-security" not in client.get("/", headers={"X-Forwarded-Proto": "https"}).headers


def test_robots_txt_and_font_type(env, monkeypatch):
    """robots.txt public qui interdit tout ; polices en font/woff2, jamais recompressées."""
    monkeypatch.setenv("APP_PASSWORD", "secret")
    anon = env[0]
    assert anon.get("/api/items").status_code == 401  # sans session
    r = anon.get("/robots.txt")
    assert r.status_code == 200 and r.text == "User-agent: *\nDisallow: /\n"
    assert anon.head("/robots.txt").status_code == 200
    r = anon.get("/static/fonts/inter-latin.woff2", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-type"] == "font/woff2"
    assert "content-encoding" not in r.headers


def test_pages_have_no_inline_script_and_no_third_party_font():
    """SEC-07, PERF-02, RGPD-01 : aucun script dans la page (CSP stricte), polices servies par Postero."""
    from pathlib import Path
    static = Path(__file__).resolve().parent.parent / "app" / "static"
    import re
    for page in ("index.html", "login.html"):
        html = (static / page).read_text()
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), page
        assert "googleapis" not in html and "gstatic" not in html, page
        assert "/static/fonts/inter-latin.woff2" in html
    css = (static / "style.css").read_text()
    assert "googleapis" not in css and "font-display:swap" in css
    for f in re.findall(r"url\(/static/fonts/([^)]+)\)", css):
        assert (static / "fonts" / f).is_file(), f


def _png(w=300, h=450) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (10, 200, 10)).save(b, "PNG")
    return b.getvalue()


def test_import_upload_checks_size_and_content(env, monkeypatch):
    """SEC-09 : envoi au dossier d'import limité en taille, et seulement de vraies images."""
    client, tmp, imp, calls = env
    monkeypatch.setattr(manual, "MAX_BYTES", 50_000)
    r = client.post("/api/import/upload", files=[
        ("files", ("Dune (2021).png", _png(), "image/png")),
        ("files", ("Faux (2020).jpg", _tiff(), "image/jpeg")),
        ("files", ("Gros (2019).png", b"\x89PNG" + b"0" * 60_000, "image/png")),
        ("files", ("notes.txt", b"bonjour", "text/plain")),
    ])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["saved"] == 1 and {x["name"] for x in d["refused"]} == {"Faux (2020).jpg", "Gros (2019).png", "notes.txt"}
    assert sorted(p.name for p in imp.iterdir()) == ["Dune (2021).png"]


def test_only_messages_written_for_people_reach_the_browser(env, monkeypatch):
    """SEC-16 : une ValueError d'une bibliothèque donne « Requête invalide » ; une UserError passe telle quelle."""
    from app import main
    from app.errors import UserError
    client = env[0]

    def boom(item_id):
        raise ValueError("chemin interne /srv/app/secret.py ligne 12")
    monkeypatch.setattr(manual, "list_for", boom)
    r = client.get("/api/items/10/manual")
    assert r.status_code == 400 and r.json() == {"detail": "Requête invalide"}

    def nice(item_id):
        raise UserError("Titre invalide")
    monkeypatch.setattr(manual, "list_for", nice)
    assert client.get("/api/items/10/manual").json() == {"detail": "Titre invalide"}


# --- fiabilité et performances (FIAB-01, FIAB-03, PERF-01, PERF-03, PERF-04, COMP-01, SEO-01) ---------------

def test_db_connections_closed_and_wal(env):
    """FIAB-01 : chaque bloc ferme sa connexion ; la base est en mode WAL (lectures pendant les écritures)."""
    import sqlite3
    from app import db
    with db.conn() as c:
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with pytest.raises(sqlite3.ProgrammingError):
        c.execute("SELECT 1")
    with db.conn() as c:
        assert c.execute("SELECT 1 FROM sqlite_master WHERE name='history_item'").fetchone()


def test_background_job_stops_on_shutdown():
    """FIAB-03 : à l'arrêt, une tâche de fond s'arrête avant le titre suivant et le dit."""
    import threading
    from app.deps import BgJob
    gate, started, seen = threading.Event(), threading.Event(), []

    def work(t):
        seen.append(t["name"])
        started.set()
        gate.wait(5)
        return 1

    BgJob.STOP.clear()  # un test précédent a pu arrêter l'application
    job = BgJob("essai")
    try:
        job.start("L1", [{"name": "a"}, {"name": "b"}, {"name": "c"}], work)
        assert started.wait(5)
        BgJob.STOP.set()
        gate.set()
        BgJob.stop_all(timeout=5)
        snap = job.snapshot()
        assert seen == ["a"] and not snap["running"]
        assert snap["errors"][-1]["message"].startswith("tâche interrompue")
    finally:
        BgJob.STOP.clear()
        BgJob.ALL.remove(job)


def test_prunable_is_linear(env, monkeypatch):
    """PERF-04 : le tri des sauvegardes à nettoyer reste rapide avec un gros journal."""
    import time as _t
    from app import posters
    rows = [{"id": i, "item_id": str(i % 2000), "restored": 0, "ts": 0, "detail": {}} for i in range(40000, 0, -1)]
    monkeypatch.setattr(db, "all_history", lambda: rows)
    monkeypatch.setattr(posters, "_backup_paths", lambda r: [])
    t0 = _t.perf_counter()
    assert posters._prunable(30) == []
    assert _t.perf_counter() - t0 < 1


def test_gzip_and_head(env):
    """PERF-01 : réponses texte compressées, images non ; COMP-01 : HEAD sur / et /api/health."""
    client = env[0]
    r = client.get("/static/app.js", headers={"accept-encoding": "gzip"})
    assert r.headers.get("content-encoding") == "gzip"
    r = client.get("/static/icons/icon-512.png", headers={"accept-encoding": "gzip"})
    assert r.status_code == 200 and "content-encoding" not in r.headers
    for path in ("/", "/api/health"):
        assert client.head(path).status_code == 200


def test_versioned_assets_cached_for_long(env):
    """PERF-03 : scripts et styles en adresse versionnée, gardés un an ; la page elle-même revérifiée."""
    import re as _re
    client = env[0]
    page = client.get("/")
    assert page.headers["cache-control"] == "no-cache"
    urls = _re.findall(r'(?:src|href)="(/static/[^"]+\.(?:js|css)\?v=[0-9a-f]+)"', page.text)
    assert {u.split("?")[0] for u in urls} >= {"/static/app.js", "/static/style.css", "/static/boot.js"}
    assert "immutable" in client.get(urls[0]).headers["cache-control"]
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert "immutable" in client.get("/static/fonts/inter-latin.woff2").headers["cache-control"]


def test_never_indexed(env):
    """SEO-01 : les moteurs de recherche n'indexent pas Postero."""
    client = env[0]
    assert 'name="robots" content="noindex, nofollow"' in client.get("/").text
    assert client.get("/api/health").headers["x-robots-tag"] == "noindex, nofollow"


def test_service_worker_and_offline_page(env, monkeypatch):
    """PWA-01 : /sw.js à la racine (portée sur tout le site) et page hors ligne, accessibles sans session ;
    le service worker ne garde jamais l'API."""
    monkeypatch.setenv("APP_PASSWORD", "secret")
    client = env[0]
    r = client.get("/sw.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert r.headers["cache-control"] == "no-cache" and "cache.put" not in r.text  # rien gardé au passage
    assert client.get("/static/offline.html").status_code == 200
    assert client.get("/api/items").status_code == 401


def test_open_page_learns_about_updates(env):
    """Une page ouverte se recharge après une mise à jour : /api/health donne l'empreinte de l'interface, la même que
    le ?v= de la page ; sw.js la porte (cache nommé par version), donc une mise à jour change sw.js."""
    import re as _re

    from app import deps
    client = env[0]
    v = client.get("/api/health").json()["version"]
    assert _re.fullmatch(r"[0-9a-f]{10}", v) and v == deps._asset_version()
    assert f"/static/app.js?v={v}" in client.get("/").text
    sw = client.get("/sw.js")
    assert sw.headers["cache-control"] == "no-cache" and "javascript" in sw.headers["content-type"]
    assert f'const VERSION = "{v}";' in sw.text and 'const VERSION = "dev"' not in sw.text
    assert '"postero-offline-" + VERSION' in sw.text and 'cache: "reload"' in sw.text
    assert 'id="ab-clear"' in client.get("/").text
