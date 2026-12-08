"""Icônes de Postero : deux affiches en éventail, celle de devant vert d'eau avec le « p » de la marque.

Usage : python3 tools/make_icons.py app/static/icons
"""
import sys

from PIL import Image, ImageDraw

S = 1024
BG = (16, 16, 20, 255)
BACK = (70, 70, 82, 255)
TEAL = (45, 212, 191, 255)
INK = (3, 43, 38, 255)


def p_letter(d, centre, sc, w=0.14):
    """Le « p » de la marque, centré sur `centre`, `sc` pixels pour une unité."""
    ox, oy = centre[0] - 0.47 * sc, centre[1] - 0.5475 * sc
    P = lambda x, y: tuple(round(v) for v in (ox + x * sc, oy + y * sc))  # noqa: E731
    cx, cy, r = 0.47, 0.43, 0.235
    d.ellipse((*P(cx - r, cy - r), *P(cx + r, cy + r)), fill=INK)
    d.ellipse((*P(cx - r + w, cy - r + w), *P(cx + r - w, cy + r - w)), fill=TEAL)
    x0 = cx - r
    # Hampe : bout carré en haut, arrondi en bas.
    d.rectangle((*P(x0, cy - r), *P(x0 + w, 0.9 - w / 2)), fill=INK)
    d.ellipse((*P(x0, 0.9 - w), *P(x0 + w, 0.9)), fill=INK)


def drawing() -> Image.Image:
    """Le dessin seul, sur fond transparent, dans un carré de S pixels."""
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    back = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(back).rounded_rectangle((330, 200, 690, 760), radius=40, fill=BACK)
    im.alpha_composite(back.rotate(12, resample=Image.BICUBIC, center=(512, 560), translate=(-60, 0)))
    front = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    df = ImageDraw.Draw(front)
    df.rounded_rectangle((350, 250, 710, 810), radius=40, fill=TEAL)
    p_letter(df, (530, 530), 380)
    im.alpha_composite(front.rotate(-6, resample=Image.BICUBIC, center=(512, 560), translate=(50, 0)))
    return im


def icon(size: int, scale: float = 1.0, rounded: bool = False) -> Image.Image:
    """Fond sombre plein (iOS et Android arrondissent eux-mêmes), dessin réduit à `scale` pour l'icône masquable."""
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if rounded:
        d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=BG)
    else:
        d.rectangle((0, 0, S, S), fill=BG)
    art = drawing()
    if scale != 1.0:
        n = round(S * scale)
        art = art.resize((n, n), Image.LANCZOS)
    im.alpha_composite(art, ((S - art.width) // 2, (S - art.height) // 2))
    return im.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    out = sys.argv[1]
    icon(192).save(f"{out}/icon-192.png")
    icon(512).save(f"{out}/icon-512.png")
    icon(512, scale=0.8).save(f"{out}/icon-maskable-512.png")  # zone sûre d'Android : 80 % au centre
    icon(180).convert("RGB").save(f"{out}/apple-touch-icon.png")
    icon(64, scale=1.15, rounded=True).save(f"{out}/favicon-64.png")
