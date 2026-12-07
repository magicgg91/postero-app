"""Moteur de rendu : recadrage 1000x1500, dégradé, textes, cadre. Le même code sert à l'aperçu et à l'export."""
import io

from PIL import Image, ImageDraw, ImageOps

from . import fonts

W, H = 1000, 1500
QUALITY = 95

DEFAULT_STYLE = {
    "frame": {"enabled": False, "thickness": 40, "color": "#ffffff"},
    "gradient": {"enabled": False, "color": "#000000", "opacity": 85, "height": 45, "position": "bottom"},
    "texts": [],
}


def _rgb(c: str, default=(255, 255, 255)):
    c = (c or "").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return default


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def open_source(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data))
    return ImageOps.exif_transpose(im).convert("RGB")


def _gradient(img: Image.Image, g: dict) -> None:
    gh = int(H * _clamp(g.get("height"), 5, 100, 45) / 100)
    opacity = _clamp(g.get("opacity"), 0, 100, 85)
    ramp = Image.linear_gradient("L").resize((W, gh))  # noir en haut -> blanc en bas
    if g.get("position") == "top":
        ramp = ImageOps.flip(ramp)
    alpha = ramp.point(lambda v: v * opacity // 100)
    layer = Image.new("RGB", (W, gh), _rgb(g.get("color"), (0, 0, 0)))
    y = 0 if g.get("position") == "top" else H - gh
    img.paste(layer, (0, y), alpha)


def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    lines = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            test = f"{cur} {word}".strip()
            if cur and draw.textlength(test, font=font) > max_w:
                lines.append(cur)
                cur = word
            else:
                cur = test
        lines.append(cur)
    return lines


def _text(img: Image.Image, t: dict, frame_px: int) -> None:
    text = str(t.get("text") or "").strip("\n")
    if not text.strip():
        return
    if t.get("upper"):
        text = text.upper()
    size = _clamp(t.get("size"), 10, 400, 80)
    font = fonts.get(t.get("font"), size)
    draw = ImageDraw.Draw(img)
    margin = max(50, frame_px + 30)
    lines = _wrap(draw, text, font, W - 2 * margin)
    asc, desc = font.getmetrics()
    line_h = asc + desc
    gap = int(size * 0.12)
    block = len(lines) * line_h + (len(lines) - 1) * gap
    pos = t.get("position", "bottom")
    if pos == "top":
        y = frame_px + 40
    elif pos == "middle":
        y = (H - block) // 2
    else:
        y = H - frame_px - 40 - block
    y += _clamp(t.get("offset"), -1500, 1500, 0)
    color = _rgb(t.get("color"))
    shadow = max(2, size // 25)
    align = t.get("align", "center")
    for line in lines:
        w = draw.textlength(line, font=font)
        x = {"left": margin, "right": W - margin - w}.get(align, (W - w) / 2)
        if t.get("shadow", True):
            draw.text((x + shadow, y + shadow), line, font=font, fill=(0, 0, 0))
        draw.text((x, y), line, font=font, fill=color)
        y += line_h + gap


def render(data: bytes, style: dict | None) -> bytes:
    """Retourne un JPEG 1000x1500 (qualité 95)."""
    style = style or {}
    img = ImageOps.fit(open_source(data), (W, H), Image.LANCZOS)
    g = {**DEFAULT_STYLE["gradient"], **(style.get("gradient") or {})}
    f = {**DEFAULT_STYLE["frame"], **(style.get("frame") or {})}
    if g["enabled"]:
        _gradient(img, g)
    frame_px = _clamp(f.get("thickness"), 0, 200, 40) if f["enabled"] else 0
    for t in style.get("texts") or []:
        _text(img, t, frame_px)
    if frame_px:
        ImageDraw.Draw(img).rectangle([0, 0, W - 1, H - 1], outline=_rgb(f.get("color")), width=frame_px)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=QUALITY, optimize=True)
    return out.getvalue()


def thumbnail(jpeg: bytes, width: int = 500) -> bytes:
    im = Image.open(io.BytesIO(jpeg))
    im.thumbnail((width, width * 3))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()
