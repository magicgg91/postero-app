"""Correctifs de l'audit de sécurité (décembre 2026) : chaque test reproduit le problème relevé."""
import io

import pytest
from PIL import Image

from app import manual, render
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
    """SEC-07 : CSP, anti-cadre, nosniff… sur les pages, l'API et les erreurs ; HSTS seulement en HTTPS."""
    client = env[0]
    for path in ("/", "/api/items", "/api/nope", "/static/app.js"):
        h = client.get(path).headers
        assert "script-src 'self'" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert h["referrer-policy"] == "same-origin" and "camera=()" in h["permissions-policy"]
        assert "strict-transport-security" not in h
    assert "max-age" in client.get("/", headers={"X-Forwarded-Proto": "https"}).headers["strict-transport-security"]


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
    monkeypatch.setattr(main.manual, "list_for", boom)
    r = client.get("/api/items/10/manual")
    assert r.status_code == 400 and r.json() == {"detail": "Requête invalide"}

    def nice(item_id):
        raise UserError("Titre invalide")
    monkeypatch.setattr(main.manual, "list_for", nice)
    assert client.get("/api/items/10/manual").json() == {"detail": "Titre invalide"}
