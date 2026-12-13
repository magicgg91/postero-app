"""Ouverture des images : JPEG, PNG et WebP seulement.

Pillow sait lire des dizaines de formats (PSD, TIFF, ICO…), dont les lecteurs les plus rares ont eu des failles.
Les images viennent ici de l'extérieur (envois, dossier d'import, adresses, sources) : seuls les trois formats
utiles sont décodés ; tout autre fichier est refusé comme une image illisible (OSError)."""
from PIL import Image

FORMATS = ("JPEG", "PNG", "WEBP")


def open_image(src) -> Image.Image:
    """Image.open limité aux formats utiles ; src : chemin ou flux binaire."""
    return Image.open(src, formats=FORMATS)
