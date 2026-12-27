"""Accès Claude (MCP) : jeton (haché, révocable), protocole JSON-RPC, outils en lecture et écritures en deux appels."""
import logging

import pytest

from app import auth, db, journal, main
from tests.test_activity import stack  # noqa: F401  (fixture : fausse pile de services)


@pytest.fixture(autouse=True)
def _no_account():
    """Sans compte local (LOCAL_AUTH=off ou rien de créé), pas de mot de passe à redemander pour le jeton."""
    db.meta_set("account", None)


def _rpc(client, tok, method, params=None, mid=1, path="/mcp"):
    msg = {"jsonrpc": "2.0", "method": method, **({"id": mid} if mid is not None else {}), **({"params": params} if params is not None else {})}
    return client.post(path, json=msg, headers={"Authorization": f"Bearer {tok}"} if tok else {})


def _call(client, tok, name, args=None):
    r = _rpc(client, tok, "tools/call", {"name": name, "arguments": args or {}})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    return res["structuredContent"], res["isError"]


def test_jeton_haché_montré_une_fois_puis_révoqué(stack):
    client, _ = stack
    client.delete("/api/mcp/token")
    assert client.get("/api/mcp").json() == {"set": False, "need_password": False}
    assert _rpc(client, "", "ping").status_code == 401
    d = client.post("/api/mcp/token", json={"write": True}).json()
    tok = d["token"]
    assert tok.startswith("pst_") and d["hint"] == tok[-4:] and d["write"] is True
    st = client.get("/api/mcp").json()
    assert "token" not in st and "hash" not in st and tok not in str(db.meta_get("mcp_token"))
    assert _rpc(client, tok, "ping").json() == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert _rpc(client, tok + "x", "ping").status_code == 401
    assert _rpc(client, None, "ping", path=f"/mcp/{tok}").status_code == 200  # connecteurs de claude.ai
    assert client.get("/mcp", headers={"Authorization": f"Bearer {tok}"}).status_code == 405
    tok2 = client.post("/api/mcp/token", json={"write": False}).json()["token"]
    assert _rpc(client, tok, "ping").status_code == 401 and _rpc(client, tok2, "ping").status_code == 200
    client.delete("/api/mcp/token")
    assert _rpc(client, tok2, "ping").status_code == 401 and client.get("/api/mcp").json()["set"] is False


def test_jeton_demande_le_mot_de_passe_et_l_administrateur(stack, monkeypatch):
    """Audit du 27 décembre 2026 : mot de passe du compte local redemandé pour créer un jeton (SEC-29) ; Réglages ›
    Accès Claude réservé à l'administrateur (SEC-19) ; jeton invalide noté au Journal (SEC-28)."""
    client, _ = stack
    pw = "mot de passe du compte local"
    auth._fails.clear()
    auth._all_fails.clear()
    auth.create_account("guillaume", pw, pw)
    assert client.get("/api/mcp").json()["need_password"] is True
    assert client.post("/api/mcp/token", json={"write": True}).status_code == 403
    assert client.post("/api/mcp/token", json={"write": True, "password": "faux"}).status_code == 403
    assert client.post("/api/mcp/token", json={"write": True, "password": pw}).json()["token"].startswith("pst_")
    monkeypatch.setattr(auth, "read_session", lambda t: {"u": "invité", "via": "oidc", "sid": "x"})
    for r in (client.get("/api/mcp"), client.post("/api/mcp/token", json={"password": pw}),
              client.delete("/api/mcp/token"), client.post("/api/account/name", json={"user": "pirate"})):
        assert r.status_code == 403
    assert _rpc(client, "pst_faux", "ping").status_code == 401
    assert any(e["action"] == "login_failed" and e["detail"].get("via") == "mcp" for e in db.events(0))


def test_initialisation_et_liste_des_outils(stack):
    client, _ = stack
    tok = client.post("/api/mcp/token", json={}).json()["token"]
    r = _rpc(client, tok, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}).json()["result"]
    assert r["protocolVersion"] == "2025-03-26" and r["capabilities"] == {"tools": {"listChanged": False}} and "confirm" in r["instructions"]
    assert _rpc(client, tok, "notifications/initialized", mid=None).status_code == 202
    tools = {t["name"]: t for t in _rpc(client, tok, "tools/list").json()["result"]["tools"]}
    assert {"stack_health", "get_queue", "get_library", "diagnose", "remove_queue_item", "add_media", "manual_import"} <= set(tools)
    assert tools["get_queue"]["annotations"]["readOnlyHint"] is True
    assert tools["remove_queue_item"]["annotations"] == {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False}
    assert "confirm" in tools["remove_queue_item"]["inputSchema"]["properties"]
    assert _rpc(client, tok, "nope").json()["error"]["code"] == -32601
    assert client.post("/mcp", content=b"{", headers={"Authorization": f"Bearer {tok}"}).status_code == 400


def test_lectures_en_fenêtres_et_arguments_stricts(stack):
    client, _ = stack
    tok = client.post("/api/mcp/token", json={}).json()["token"]
    q, err = _call(client, tok, "get_queue", {"limit": 2})
    assert not err and q["returned"] == 2 and q["total"] == 5 and q["truncated"] is True and q["degraded"] == []
    q2, _ = _call(client, tok, "get_queue", {"offset": 4, "limit": 2})
    assert q2["returned"] == 1 and q2["truncated"] is False
    h, _ = _call(client, tok, "stack_health")
    assert {s["name"] for s in h["services"]} >= {"Radarr", "Prowlarr", "Transmission"}
    e, err = _call(client, tok, "get_queue", {"titre": "Dune"})
    assert err and "titre" in e["error"] and "offset, limit" in e["error"]
    e, err = _call(client, tok, "diagnose", {"service": "radarr"})
    assert err and "arr_id" in e["error"]
    e, err = _call(client, tok, "diagnose", {"service": "radarr", "arr_id": "1"})
    assert err and "arr_id" in e["error"]
    lib, err = _call(client, tok, "get_library", {"query": "zzz-introuvable"})
    assert not err and lib["total"] == 0 and lib["items"] == []


def test_écriture_en_deux_appels_et_journal(stack):
    client, s = stack
    tok = client.post("/api/mcp/token", json={"write": True}).json()["token"]
    p, err = _call(client, tok, "remove_queue_item", {"queue_id": "radarr:501", "blocklist": True})
    assert not err and p["applied"] is False and "Dune" in p["summary"] and p["confirm"] and len(p["effects"]) == 2
    assert any(i["id"] == "radarr:501" for i in _call(client, tok, "get_queue")[0]["items"])  # rien n'a bougé
    e, err = _call(client, tok, "remove_queue_item", {"queue_id": "radarr:501", "confirm": p["confirm"]})
    assert err and "autres arguments" in e["error"]  # jeton lié aux arguments, et consommé
    p = _call(client, tok, "remove_queue_item", {"queue_id": "radarr:501", "blocklist": True})[0]
    r, err = _call(client, tok, "remove_queue_item", {"queue_id": "radarr:501", "blocklist": True, "confirm": p["confirm"]})
    assert not err and r["applied"] is True and r["result"]["ok"] is True
    assert not any(i["id"] == "radarr:501" for i in _call(client, tok, "get_queue")[0]["items"])
    again, err = _call(client, tok, "remove_queue_item", {"queue_id": "radarr:501", "blocklist": True, "confirm": p["confirm"]})
    assert err  # usage unique
    d, err = _call(client, tok, "clean_queue", {"dry_run": True})
    assert not err and "confirm" not in d and d["applied"] is False
    e = [x for x in journal.feed(1) if x["kind"] == "activity" and x["action"] == "remove"][0]
    assert e["actor"] == "mcp" and e["detail"]["title"].startswith("Dune")


def test_jeton_en_lecture_seule(stack):
    client, _ = stack
    tok = client.post("/api/mcp/token", json={"write": False}).json()["token"]
    e, err = _call(client, tok, "pause_downloads", {})
    assert err and "lecture seule" in e["error"] and "mcp_token.write" in e["error"]
    assert client.put("/api/mcp", json={"write": True}).json()["write"] is True
    p, err = _call(client, tok, "pause_downloads", {})
    assert not err and p["summary"] == "Mettre en pause tous les téléchargements"


def test_jeton_masqué_dans_le_journal_d_accès():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4", "POST", "/mcp/pst_secret", "1.1", 200), None)
    main._HideMcpToken().filter(rec)
    assert "pst_secret" not in rec.getMessage()
