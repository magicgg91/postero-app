"""Optimisations de performance (audit du 27 décembre 2026) : chacune garde le comportement, ces tests le vérifient."""
from app import arr, emby, tls, transmission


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
