"""« Quoi de neuf » et « À propos » : contrôle du journal, vu / fermé, version installée, nouvelle version sur GitHub."""
import copy
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import changelog, config, db, main

SHA_A = "a" * 40
SHA_B = "b" * 40


def _entry(v, date="2026-12-10", **item):
    return {"version": v, "date": date, "items": [{"kind": "new", "text": "Une nouveauté.", **item}]}


@pytest.fixture()
def client():
    with TestClient(main.app) as c:
        yield c


def test_le_journal_livre_est_valide_et_a_jour():
    entries = changelog.load()
    # Règle du dépôt : chaque PR ajoute son entrée en tête, avec le numéro de version de l'application.
    assert entries[0]["version"] == changelog.VERSION
    assert all(it["text"] and it["kind"] in changelog.KINDS for e in entries for it in e["items"])


@pytest.mark.parametrize("bad", [
    {"entries": []},
    {"entries": "x"},
    [],
    {"entries": [_entry(2), _entry(3)]},                        # numéros croissants
    {"entries": [_entry(3), _entry(3)]},                        # numéros égaux
    {"entries": [_entry(True)]},                                # booléen
    {"entries": [_entry("3")]},                                 # texte
    {"entries": [_entry(0)]},
    {"entries": [_entry(3, date="2026-02-30")]},                # date impossible
    {"entries": [_entry(3, date="10/12/2026")]},
    {"entries": [_entry(3, text="<b>gras</b>")]},              # HTML
    {"entries": [_entry(3, text="   ")]},
    {"entries": [_entry(3, text="x" * 301)]},
    {"entries": [_entry(3, text="deux\nlignes")]},              # caractère de contrôle
    {"entries": [_entry(3, kind="autre")]},
    {"entries": [_entry(3, en="")]},                            # traduction vide
    {"entries": [_entry(3, en="<b>bold</b>")]},
    {"entries": [_entry(3, en="x" * 301)]},
    {"entries": [_entry(3, en=None)]},
    {"entries": [{"version": 3, "date": "2026-12-10", "items": []}]},
    {"entries": [{"version": 3, "date": "2026-12-10", "items": [{"kind": "fix", "text": "a"}] * 21}]},
])
def test_un_journal_abime_est_refuse_en_entier(bad):
    with pytest.raises(ValueError):
        changelog.clean(bad)


def test_les_champs_inconnus_sont_ecartes():
    raw = {"entries": [{**_entry(3, admin=True, extra="x"), "autre": 1}], "meta": 2}
    assert changelog.clean(raw) == [{"version": 3, "date": "2026-12-10", "items": [{"kind": "new", "text": "Une nouveauté."}]}]


def test_toutes_les_lignes_du_journal_ont_une_traduction_anglaise():
    missing = [(e["version"], it["text"]) for e in changelog.load() for it in e["items"] if not it.get("en")]
    assert not missing


def test_traduction_gardee_et_rendue_selon_la_langue():
    raw = {"entries": [{"version": 3, "date": "2026-12-10", "items": [
        {"kind": "new", "text": "Une nouveauté.", "en": " Something new. "},
        {"kind": "fix", "text": "Une correction."},
    ]}]}
    entries = changelog.clean(raw)
    assert entries[0]["items"] == [{"kind": "new", "text": "Une nouveauté.", "en": "Something new."},
                                   {"kind": "fix", "text": "Une correction."}]
    fr = changelog.localized(entries, "fr")
    en = changelog.localized(entries, "en")
    assert [it["text"] for it in fr[0]["items"]] == ["Une nouveauté.", "Une correction."]
    assert [it["text"] for it in en[0]["items"]] == ["Something new.", "Une correction."]  # sans traduction : français
    assert all("en" not in it for e in fr + en for it in e["items"])
    assert (en[0]["version"], en[0]["date"]) == (3, "2026-12-10")
    assert entries[0]["items"][0]["text"] == "Une nouveauté."  # l'original n'est pas modifié


def test_vu_et_ferme_montent_seulement_et_jamais_au_dela(client):
    last = changelog.latest()
    db.meta_set("news_seen", 0)
    db.meta_set("news_dismissed", 0)
    n = client.get("/api/news").json()
    assert (n["latest"], n["seen"], n["dismissed"]) == (last, 0, 0) and n["entries"][0]["version"] == last
    assert client.post("/api/news", json={"seen": 5}).json()["seen"] == 5
    assert client.post("/api/news", json={"seen": 3}).json()["seen"] == 5       # ne redescend pas
    assert client.post("/api/news", json={"dismissed": 99999}).json()["dismissed"] == last  # pas au-delà
    for bad in ({"seen": -1}, {"seen": "7"}, {"dismissed": True}, {"seen": 1.5}):
        assert client.post("/api/news", json=bad).status_code == 400
    assert client.get("/api/news").json()["seen"] == 5


def test_nouvelle_installation_sans_bandeau_ancienne_avec():
    db.meta_set("news_seen", None)
    changelog.init_news(existing_install=False)
    assert changelog.news_state()["seen"] == changelog.news_state()["dismissed"] == changelog.latest()
    db.meta_set("news_seen", None)
    changelog.init_news(existing_install=True)
    assert changelog.news_state()["seen"] == changelog.news_state()["dismissed"] == 0
    changelog.init_news(existing_install=False)  # déjà initialisé : rien ne change
    assert changelog.news_state()["seen"] == 0


def test_commit_lu_dans_le_dossier_git(tmp_path):
    g = tmp_path / ".git"
    (g / "refs" / "heads").mkdir(parents=True)
    (g / "HEAD").write_text("ref: refs/heads/main\n")
    (g / "refs" / "heads" / "main").write_text(SHA_A + "\n")
    assert changelog.git_commit(g) == SHA_A
    (g / "refs" / "heads" / "main").unlink()
    (g / "packed-refs").write_text(f"# pack-refs\n{SHA_B} refs/heads/main\n")
    assert changelog.git_commit(g) == SHA_B
    (g / "HEAD").write_text("ref: ../../etc/passwd\n")
    assert changelog.git_commit(g) is None
    assert changelog.git_commit(tmp_path / "absent") is None


@pytest.fixture()
def github(monkeypatch):
    """Faux GitHub : branche main et journal de cette version."""
    state = {"calls": [], "main": SHA_B, "status": 200, "remote": None}
    remote = copy.deepcopy(json.loads(changelog.FILE.read_text("utf-8")))
    remote["entries"].insert(0, _entry(changelog.VERSION + 1, text="Ce qui arrive."))
    state["remote"] = json.dumps(remote).encode()

    def handler(req: httpx.Request) -> httpx.Response:
        state["calls"].append(req.url.path)
        assert req.url.host == "api.github.com"
        if req.url.path == f"/repos/{changelog.REPO}/branches/main":
            if state["status"] != 200:
                return httpx.Response(state["status"], headers={"location": "https://exemple.org/"})
            return httpx.Response(200, json={"name": "main", "commit": {"sha": state["main"]}})
        if req.url.path == f"/repos/{changelog.REPO}/contents/app/changelog.json":
            assert req.url.params["ref"] == state["main"]
            return httpx.Response(200, content=state["remote"])
        return httpx.Response(404)

    monkeypatch.setattr(changelog, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(changelog, "installed_commit", lambda: SHA_A)
    monkeypatch.delenv("POSTERO_UPDATE_CHECK", raising=False)
    changelog.reset_cache()
    yield state
    changelog.reset_cache()


def test_nouvelle_version_et_ce_qu_elle_apporte(github, client):
    r = client.get("/api/update-check").json()
    assert r["state"] == "ok" and r["upToDate"] is False and r["latest"] == SHA_B
    assert [e["version"] for e in r["upcoming"]] == [changelog.VERSION + 1]
    assert r["upcoming"][0]["items"][0]["text"] == "Ce qui arrive."


def test_une_demande_par_heure_et_par_minute_au_plus(github, monkeypatch):
    changelog.update_check()
    changelog.update_check()
    changelog.update_check(force=True)  # moins d'une minute après : le résultat gardé
    assert github["calls"].count(f"/repos/{changelog.REPO}/branches/main") == 1
    monkeypatch.setitem(changelog._cache, "at", changelog._cache["at"] - 61)
    changelog.update_check()            # sans « Vérifier maintenant » : gardé une heure
    assert github["calls"].count(f"/repos/{changelog.REPO}/branches/main") == 1
    changelog.update_check(force=True)
    assert github["calls"].count(f"/repos/{changelog.REPO}/branches/main") == 2


def test_a_jour(github):
    github["main"] = SHA_A
    r = changelog.update_check()
    assert r["state"] == "ok" and r["upToDate"] is True and r["upcoming"] == []
    assert github["calls"] == [f"/repos/{changelog.REPO}/branches/main"]  # pas de journal à lire


def test_journal_distant_abime_ne_donne_rien(github):
    github["remote"] = b'{"entries": [{"version": 999, "date": "2026-12-11", "items": [{"kind": "new", "text": "<script>"}]}]}'
    r = changelog.update_check()
    assert r["state"] == "ok" and r["upToDate"] is False and r["upcoming"] == []


@pytest.mark.parametrize("status", [500, 301, 403])
def test_panne_ou_redirection_donne_indisponible(github, status):
    github["status"] = status
    assert changelog.update_check()["state"] == "indisponible"
    assert len(github["calls"]) == 1  # aucune redirection suivie, aucun nouvel essai


def test_reponse_trop_grande(github, monkeypatch):
    monkeypatch.setattr(changelog, "MAX_BYTES", 10)
    assert changelog.update_check()["state"] == "indisponible"


def test_verification_coupee_ou_version_inconnue(github, monkeypatch):
    monkeypatch.setenv("POSTERO_UPDATE_CHECK", "off")
    assert changelog.update_check() == {"state": "desactive"}
    monkeypatch.delenv("POSTERO_UPDATE_CHECK")
    monkeypatch.setattr(changelog, "installed_commit", lambda: None)
    assert changelog.update_check() == {"state": "developpement"}
    assert github["calls"] == []


def test_a_propos(client, monkeypatch):
    monkeypatch.setattr(changelog, "installed_commit", lambda: SHA_A)
    f = config.DATA_DIR / "settings.json"
    before = f.read_text("utf-8") if f.exists() else None
    client.put("/api/settings", json={"tmdb_key": "cle-secrete-tmdb", "tmdb_enabled": True, "tpdb_enabled": False, "fanart_enabled": False})
    a = client.get("/api/about").json()
    assert a["commit"] == SHA_A and a["version"] == changelog.VERSION and a["repo"] == changelog.REPO
    assert a["sources"] == ["tmdb"] and a["check"] is True
    assert "tmdb_key" not in a and "cle-secrete-tmdb" not in json.dumps(a)  # aucun secret
    if before is None:  # réglages remis comme avant, pour les autres tests
        f.unlink()
    else:
        f.write_text(before, "utf-8")


def test_version_installee(monkeypatch, tmp_path):
    monkeypatch.setenv("POSTERO_COMMIT", SHA_B.upper())
    assert changelog.installed_commit() == SHA_B
    monkeypatch.setenv("POSTERO_COMMIT", "pas-un-commit")
    monkeypatch.setattr(changelog, "COMMIT_FILE", tmp_path / "COMMIT")
    (tmp_path / "COMMIT").write_text(SHA_A + "\n")
    assert changelog.installed_commit() == SHA_A
    (tmp_path / "COMMIT").unlink()
    assert changelog.installed_commit() is None  # ni variable, ni fichier, ni dossier .git : « non précisée »
