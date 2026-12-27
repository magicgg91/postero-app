"""Optimisations de performance (audit du 27 décembre 2026) : chacune garde le comportement, ces tests le vérifient."""
from app import arr, emby, tls, transmission
from test_api import env  # noqa: F401  (fixture : faux serveur Emby)


def test_outgoing_clients_share_one_tls_context():
    """Lot 1 : un seul contexte TLS pour tous les clients (31,6 ms par client sinon)."""
    clients = [arr.Arr("radarr", "https://radarr.example", "k"), emby.Emby("https://emby.example", "k"),
               transmission.Transmission("https://tr.example")]
    for c in clients:
        assert c.c._transport._pool._ssl_context is tls.CONTEXT


def test_data_version_ignores_journal_and_background_notes(tmp_path, monkeypatch):
    """Lot 2 : le relevé du Journal (événements, note arr_journal) ne vide plus les caches des titres ; une écriture
    qui compte, d'un autre processus aussi, les vide."""
    import sqlite3
    import time

    from app import config, db
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    db.init()
    before = db.data_gen()
    db.meta_set("arr_journal", {"x": time.time()})
    db.add_events_at([(time.time(), "activity", "grab", "radarr", {"name": "Essai"})])
    db.add_scan(time.time(), 1.0, 1, 0, 0, None, True)
    assert db.data_gen() == before
    db.meta_set("reco_ignored", {"1": ["*"]})
    after = db.data_gen()
    assert after != before
    other = sqlite3.connect(config.DATA_DIR / "app.db")
    with other:
        other.execute("INSERT OR REPLACE INTO decisions VALUES('42', 'ignored')")
    other.close()
    assert db.data_gen() != after


def test_poster_url_version_changes_when_a_poster_is_applied(env):  # noqa: F811
    """Lot 3 : l'adresse de l'affiche porte sa version (gardée une semaine) ; poser une affiche la change."""
    import io

    from PIL import Image
    client, tmp, imp, calls = env
    client.post("/api/scan")
    pv = {i["id"]: i["pv"] for i in client.get("/api/items?status=all").json()["items"]}
    assert pv["10"].startswith("t.")  # étiquette d'image du serveur, puis dernière affiche posée par Postero
    assert client.get("/api/emby-image/10?w=300&v=t.").headers["cache-control"] == "private, max-age=604800"
    assert client.get("/api/emby-image/10?w=300").headers["cache-control"] == "private, max-age=60"
    b = io.BytesIO()
    Image.new("RGB", (200, 300), (10, 120, 200)).save(b, "JPEG")
    (imp / "Dune (2021).jpg").write_bytes(b.getvalue())
    client.post("/api/import/rescan")
    client.post("/api/apply", json={"item_id": "10", "source": {"kind": "import", "ref": "Dune (2021).jpg"}, "style": None,
                                    "dry_run": False})
    after = {i["id"]: i["pv"] for i in client.get("/api/items?status=all").json()["items"]}
    assert after["10"] != pv["10"] and after["10"].startswith("t.")


def test_library_list_kept_per_filter_and_data_version(env, monkeypatch):  # noqa: F811
    """Lot 6 : changer de page ne refait pas le parcours des titres ; une écriture (décision) le refait."""
    from app.routes import items as route
    client, *_ = env
    client.post("/api/scan")
    walks = []
    orig = route._walk
    monkeypatch.setattr(route, "_walk", lambda *a, **k: (walks.append(1), orig(*a, **k))[1])
    first = client.get("/api/items?status=all&limit=1&offset=0").json()
    second = client.get("/api/items?status=all&limit=1&offset=1").json()
    assert len(walks) == 1 and first["total"] == second["total"] == 2
    assert first["items"][0]["id"] != second["items"][0]["id"]
    client.post("/api/items/10/decision", json={"status": "ignored"})
    after = client.get("/api/items?status=all&limit=1&offset=0").json()
    assert len(walks) == 2 and after["counts"]["ignored"] == first["counts"]["ignored"] + 1
