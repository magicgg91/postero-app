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
