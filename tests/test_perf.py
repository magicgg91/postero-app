"""Optimisations de performance (audit du 27 décembre 2026) : chacune garde le comportement, ces tests le vérifient."""
from app import arr, emby, tls, transmission


def test_outgoing_clients_share_one_tls_context():
    """Lot 1 : un seul contexte TLS pour tous les clients (31,6 ms par client sinon)."""
    clients = [arr.Arr("radarr", "https://radarr.example", "k"), emby.Emby("https://emby.example", "k"),
               transmission.Transmission("https://tr.example")]
    for c in clients:
        assert c.c._transport._pool._ssl_context is tls.CONTEXT
