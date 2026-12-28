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
    # Images : Postero, et les vignettes ThePosterDB chargées par le navigateur (28 décembre 2026) ; TMDB et Fanart.tv
    # passent par le relais, jamais directement
    img = next(d for d in client.get("/").headers["content-security-policy"].split("; ") if d.startswith("img-src"))
    assert img == "img-src 'self' data: blob: https://images.theposterdb.com"


def test_robots_txt_and_font_type(env, anonymous):
    """robots.txt public qui interdit tout ; polices en font/woff2, jamais recompressées."""
    anon = env[0]
    assert anon.get("/api/items").status_code == 401  # sans session
    r = anon.get("/robots.txt")
    assert r.status_code == 200 and r.text == "User-agent: *\nDisallow: /\n"
    assert anon.head("/robots.txt").status_code == 200
    r = anon.get("/static/fonts/geist-latin.woff2", headers={"Accept-Encoding": "gzip"})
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
        assert "/static/fonts/geist-latin.woff2" in html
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
    assert "immutable" in client.get("/static/fonts/geist-latin.woff2").headers["cache-control"]


def test_never_indexed(env):
    """SEO-01 : les moteurs de recherche n'indexent pas Postero."""
    client = env[0]
    assert 'name="robots" content="noindex, nofollow"' in client.get("/").text
    assert client.get("/api/health").headers["x-robots-tag"] == "noindex, nofollow"


def test_service_worker_and_offline_page(env, anonymous):
    """PWA-01 : /sw.js à la racine (portée sur tout le site) et page hors ligne, accessibles sans session ;
    le service worker ne garde jamais l'API."""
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


# --- audit du 27 décembre 2026, lot 3 ------------------------------------------------------------------------------
def test_keys_never_in_error_messages():
    """SEC-20 : une erreur HTTP de TMDB ou de Fanart.tv ne montre jamais l'adresse appelée, qui porte la clé."""
    import httpx

    from app.errors import UserError, public, redact
    req = httpx.Request("GET", "https://api.themoviedb.org/3/movie/603/images?api_key=SECRETV3KEY1234&x=1")
    e = httpx.HTTPStatusError("Client error '401' for url '" + str(req.url) + "'", request=req,
                              response=httpx.Response(401, request=req))
    assert "SECRET" not in public(e) and "401" in public(e)
    assert "SECRET" not in public(ValueError("boom " + str(req.url))) and "x=1" in public(ValueError(str(req.url)))
    assert public(UserError("Clé TMDB à renseigner")) == "Clé TMDB à renseigner"
    assert redact("…?apikey=abc&token=def") == "…?apikey=…&token=…"


def test_log_lines_hide_keys(caplog):
    """SEC-20 : toute ligne de journal masque les clés passées dans une adresse."""
    import logging

    from app import main  # noqa: F401  (pose la fabrique de lignes de journal)
    with caplog.at_level(logging.WARNING, logger="postero"):
        logging.getLogger("postero").warning("échec : %s", "https://webservice.fanart.tv/v3/movies/603?api_key=SECRETFANART")
    assert "SECRETFANART" not in caplog.text and "api_key=…" in caplog.text


def test_relayed_images_must_be_real_images(env, monkeypatch):
    """SEC-24 : une « image » du serveur multimédia qui n'est pas un JPEG, PNG ou WebP n'est pas relayée ; le type
    vient des premiers octets, pas de l'en-tête du service. SEC-31 : gardée en privé seulement."""
    from app import deps, images
    client = env[0]
    client.post("/api/scan")
    srv, _ = deps.server_for("10")
    monkeypatch.setattr(type(srv), "get_image", lambda self, *a, **k: (b"<script>alert(1)</script>", "image/jpeg"))
    assert client.get("/api/emby-image/10").status_code == 404
    png = io.BytesIO()
    Image.new("RGB", (4, 4)).save(png, "PNG")
    monkeypatch.setattr(type(srv), "get_image", lambda self, *a, **k: (png.getvalue(), "text/html"))
    r = client.get("/api/emby-image/10")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"].startswith("private")
    assert client.get("/api/emby-image/..%2Fetc").status_code in (404, 422)
    assert images.sniff(b"RIFF\0\0\0\0WEBPVP8 ") == "image/webp" and images.sniff(b"GIF89a") is None


def test_api_data_never_cached(env):
    """SEC-31 : les réponses de l'API ne sont gardées ni par le navigateur ni par un proxy."""
    client = env[0]
    for path in ("/api/items", "/api/health", "/api/settings"):
        assert client.get(path).headers["cache-control"] == "no-store", path


def test_pixel_bombs_refused():
    """SEC-27 : au-delà de 60 Mpx, l'image est refusée avant d'être décodée."""
    from app import images
    big = io.BytesIO()
    Image.new("1", (8000, 8000)).save(big, "PNG")  # 64 Mpx, petit fichier
    with pytest.raises(Image.DecompressionBombError):
        images.open_image(io.BytesIO(big.getvalue())).load()


def test_hidden_ipv4_in_ipv6_refused():
    """SEC-33 : une adresse IPv6 qui porte une adresse IPv4 (::127.0.0.1, NAT64, ::ffff:…) est refusée."""
    from app.errors import UserError
    for ip in ("::127.0.0.1", "64:ff9b::7f00:1", "::ffff:127.0.0.1", "2002:7f00:1::1"):
        with pytest.raises(UserError):
            manual._check_host("x", resolve=lambda h, p, ip=ip: [(None, None, None, None, (ip, 0))])
    assert manual._check_host("x", resolve=lambda h, p: [(None, None, None, None, ("2606:4700::1111", 0))]) == "2606:4700::1111"


def test_huge_history_number_is_a_clean_error(env):
    """SEC-33 : un numéro d'opération trop grand est refusé proprement (plus d'erreur 500)."""
    client = env[0]
    assert client.get("/api/history/99999999999999999999999/thumb/before").status_code == 422
    assert client.post("/api/history/0/restore").status_code == 422


def test_rutorrent_answers_without_xml_entities():
    """SEC-32 : les réponses XML-RPC sont lues sans entités ni DTD."""
    import xmlrpc.client

    from app import rutorrent  # noqa: F401
    bomb = (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><methodResponse><params><param><value>'
            b'<string>&a;</string></value></param></params></methodResponse>')
    with pytest.raises(Exception, match="(?i)entit"):
        xmlrpc.client.loads(bomb)


def test_boot_groups_the_startup_calls(env, monkeypatch):
    """PERF-07 : /api/boot rend les réponses des routes d'amorçage ; une partie en erreur est seulement absente."""
    from app import activity
    client = env[0]
    b = client.get("/api/boot").json()
    for path in ("/api/me", "/api/account", "/api/settings", "/api/news", "/api/fonts", "/api/presets", "/api/filters",
                 "/api/activity/services", "/api/home"):
        assert b[path] == client.get(path).json(), path
    assert "emby_key" not in b["/api/settings"] and b["/api/settings"]["emby_key_set"]  # jamais de secret

    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(activity, "services", boom)
    b = client.get("/api/boot").json()
    assert "/api/activity/services" not in b and "/api/home" in b


def test_failed_saga_retried_after_a_day(env, monkeypatch):
    """FIAB-05 : une saga en échec n'est pas redemandée à chaque affichage ; sa liste d'avant reste ; écritures
    simultanées sans perte."""
    import threading
    import time as t

    from app import collections, db
    db.meta_set("col_parts", {"10": {"ids": [1, 2], "at": 0}})

    class Tmdb:
        calls = 0

        def collection_parts(self, tid):
            Tmdb.calls += 1
            raise RuntimeError("404")
    monkeypatch.setattr(collections.deps, "make_tmdb", lambda cfg: Tmdb())
    monkeypatch.setattr(collections.time, "sleep", lambda s: None)
    collections._parts_fill([10], {})
    k = db.meta_get("col_parts")["10"]
    assert Tmdb.calls == 1 and k["ids"] == [1, 2]
    left = collections.PARTS_TTL - (t.time() - k["at"])
    assert collections.PARTS_RETRY - 60 < left <= collections.PARTS_RETRY  # redemandée dans un jour, pas avant
    ths = [threading.Thread(target=collections._parts_save, args=(100 + i, [{"id": i, "release_date": "2000-01-01"}]))
           for i in range(20)]
    [x.start() for x in ths]
    [x.join() for x in ths]
    assert all(str(100 + i) in db.meta_get("col_parts") for i in range(20))


def test_schema_has_a_version_and_migrates_old_bases(tmp_path, monkeypatch):
    """FIAB-04 : la base porte son numéro de schéma ; une base d'avant (sans numéro, colonnes manquantes) est mise à
    jour ; une base plus récente n'est pas touchée."""
    import sqlite3

    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    old = sqlite3.connect(tmp_path / "app.db")
    old.executescript("CREATE TABLE items(id TEXT PRIMARY KEY, type TEXT, name TEXT, original TEXT, year INTEGER, path TEXT,"
                      " tmdb INTEGER, parent_id TEXT, idx INTEGER, library TEXT, series_name TEXT, has_primary INTEGER);"
                      "CREATE TABLE history(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, item_id TEXT, name TEXT, source TEXT,"
                      " mode TEXT, detail TEXT, restored INTEGER DEFAULT 0);"
                      "INSERT INTO items(id, name) VALUES('1', 'Alien');")
    old.commit()
    old.close()
    db.init()
    assert db.schema_version() == db.SCHEMA_VERSION >= 3
    with db.conn() as c:
        assert {"added", "rating", "genres"} <= db._columns(c, "items") and "actor" in db._columns(c, "history")
        assert c.execute("SELECT name FROM items").fetchone()[0] == "Alien"  # données gardées
        c.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 5}")
    db.init()  # plus récente : laissée telle quelle
    assert db.schema_version() == db.SCHEMA_VERSION + 5


def test_head_and_favicon(env):
    """COMP-02 : HEAD répond sur la connexion, le manifeste et le service worker ; /favicon.ico est public."""
    client = env[0]
    for path in ("/auth/login", "/manifest.webmanifest", "/sw.js", "/favicon.ico"):
        assert client.head(path).status_code == 200, path
    client.cookies.clear()
    r = client.get("/favicon.ico", follow_redirects=False)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_ip_addresses_erased_after_30_days(env):
    """RGPD-03 : l'adresse IP d'une connexion est effacée du journal après 30 jours ; l'événement reste."""
    import time as t
    old = t.time() - 31 * 86400
    db.add_events_at([(old, "account", "login", "user", {"via": "local", "user": "g", "ip": "203.0.113.9"})])
    db.add_event("account", "login", {"via": "local", "user": "g", "ip": "198.51.100.1"})
    evs = {e["detail"].get("user") + str(round(e["ts"] - old) > 86400): e["detail"] for e in db.events(0) if e["action"] == "login"}
    assert evs["gFalse"] == {"via": "local", "user": "g"} and evs["gTrue"]["ip"] == "198.51.100.1"


def test_tmdb_and_fanart_images_are_relayed(env, monkeypatch):
    """RGPD-04 : les images de TMDB et Fanart.tv passent par Postero ; toute autre adresse est refusée ; la CSP ne
    laisse plus le navigateur les demander lui-même."""
    import contextlib

    from app.routes import relay
    asked = []

    class R:
        status_code = 200

        def iter_bytes(self):
            yield b"\xff\xd8\xff\xe0" + b"0" * 100

    class C:
        @contextlib.contextmanager
        def stream(self, method, url, **kw):
            asked.append(url)
            yield R()
    monkeypatch.setattr(relay, "client", lambda: C())
    monkeypatch.setattr(relay, "_cache", relay.OrderedDict())
    monkeypatch.setattr(relay, "_cached", 0)
    client = env[0]
    ok = "https://image.tmdb.org/t/p/w342/abc123.jpg"
    r = client.get("/api/ext-image", params={"u": ok})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and asked == [ok]
    assert r.headers["cache-control"].startswith("private")
    # Redemandée : servie de la mémoire, sans nouvelle requête vers TMDB
    again = client.get("/api/ext-image", params={"u": ok})
    assert again.status_code == 200 and again.content == r.content and asked == [ok]
    assert client.get("/api/ext-image", params={"u": "https://assets.fanart.tv/preview/movies/1/movieposter/a-b.jpg"}).status_code == 200
    for bad in ("https://evil.example/x.jpg", "https://image.tmdb.org/t/p/w342/../../x.jpg", "http://image.tmdb.org/t/p/w92/a.jpg",
                "https://image.tmdb.org.evil.example/t/p/w92/a.jpg"):
        assert client.get("/api/ext-image", params={"u": bad}).status_code in (400, 422), bad
    assert len(asked) == 2
    assert "tmdb" not in client.get("/").headers.get("content-security-policy", "")


def test_relay_memory_is_bounded(monkeypatch):
    """Mémoire des images relayées : 32 Mo au plus, les plus anciennes sortent ; une grande image n'est pas gardée."""
    from app.routes import relay
    monkeypatch.setattr(relay, "_cache", relay.OrderedDict())
    monkeypatch.setattr(relay, "_cached", 0)
    monkeypatch.setattr(relay, "CACHE_BYTES", 100)
    for i in range(5):
        relay._remember(f"u{i}", b"x" * 30, "image/jpeg")
    assert list(relay._cache) == ["u2", "u3", "u4"] and relay._cached == 90
    relay._recall("u2")  # relue : passe en dernier
    relay._remember("u5", b"x" * 30, "image/jpeg")
    assert list(relay._cache) == ["u4", "u2", "u5"]
    relay._remember("big", b"x" * (relay.CACHE_ITEM + 1), "image/jpeg")
    assert "big" not in relay._cache


def test_session_key_from_a_docker_secret(env, tmp_path, monkeypatch):
    """SEC-33 : SESSION_SECRET_FILE donne la clé de signature (secret Docker), hors de la base."""
    from app import auth
    f = tmp_path / "k"
    f.write_text("cle-du-secret-docker\n")
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.setenv("SESSION_SECRET_FILE", str(f))
    assert auth._secret() == b"cle-du-secret-docker"
