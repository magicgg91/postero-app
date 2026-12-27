"""Ouverture des images : JPEG, PNG et WebP seulement.

Pillow sait lire des dizaines de formats (PSD, TIFF, ICO…), dont les lecteurs les plus rares ont eu des failles.
Les images viennent ici de l'extérieur (envois, dossier d'import, adresses, sources) : seuls les trois formats
utiles sont décodés ; tout autre fichier est refusé comme une image illisible (OSError)."""
from PIL import Image

FORMATS = ("JPEG", "PNG", "WEBP")
# Plafond de pixels propre à Postero (audit SEC-27 du 27 décembre 2026) : Pillow refuse avant décodage
# (DecompressionBombError) une image de plus de deux fois ce plafond, soit 60 Mpx ; une affiche en compte 6
# (2000 × 3000), un original de TMDB 24 au plus (4000 × 6000). Pillow fixe sinon 179 Mpx.
Image.MAX_IMAGE_PIXELS = 30_000_000

# Images relayées au navigateur (serveur multimédia, Radarr, Sonarr) : type lu dans les premiers octets, jamais celui
# annoncé par le service (audit SEC-24) : un service compromis ne peut pas faire servir du HTML depuis Postero.
_MAGIC = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"))


def sniff(data: bytes) -> str | None:
    """Type MIME d'une image JPEG, PNG ou WebP d'après ses premiers octets ; None pour tout autre contenu."""
    for magic, mime in _MAGIC:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def open_image(src) -> Image.Image:
    """Image.open limité aux formats utiles ; src : chemin ou flux binaire."""
    return Image.open(src, formats=FORMATS)
