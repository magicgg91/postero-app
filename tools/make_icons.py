# Usage : python3 tools/make_icons.py app/static/icons
"""Icône Postero : un « p » blanc et le point vert d'eau de la marque, sur fond sombre."""
import sys
from PIL import Image, ImageDraw
out = sys.argv[1]
S = 1024
def icon(size, pad_ratio, rounded):
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    bg = (16, 16, 20, 255)
    if rounded:
        d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=bg)
    else:
        d.rectangle((0, 0, S, S), fill=bg)
    k = 1 - 2 * pad_ratio          # échelle du dessin dans la zone utile
    o = S * pad_ratio
    P = lambda x, y: tuple(round(v) for v in (o + (x - 0.06) * S * k, o + (y - 0.04) * S * k))
    white = (236, 236, 241, 255); teal = (45, 212, 191, 255)
    w = 0.115                      # épaisseur du trait
    # Boucle du « p » : anneau.
    cx, cy, r = 0.47, 0.43, 0.235
    d.ellipse((*P(cx - r, cy - r), *P(cx + r, cy + r)), fill=white)
    d.ellipse((*P(cx - r + w, cy - r + w), *P(cx + r - w, cy + r - w)), fill=bg)
    # Hampe.
    x0 = cx - r
    # Hampe : un rectangle à bout carré en haut, arrondi en bas.
    d.rectangle((*P(x0, cy - r), *P(x0 + w, 0.9 - w / 2)), fill=white)
    d.ellipse((*P(x0, 0.9 - w), *P(x0 + w, 0.9)), fill=white)
    # Point.
    dr = 0.075
    d.ellipse((*P(0.83 - dr, 0.665 - 2 * dr + 0.0), *P(0.83 + dr, 0.665)), fill=teal)
    return im.resize((size, size), Image.LANCZOS)
icon(192, 0.16, False).save(f"{out}/icon-192.png")
icon(512, 0.16, False).save(f"{out}/icon-512.png")
icon(512, 0.24, False).save(f"{out}/icon-maskable-512.png")
icon(180, 0.16, False).convert("RGB").save(f"{out}/apple-touch-icon.png")
icon(64, 0.10, True).save(f"{out}/favicon-64.png")
