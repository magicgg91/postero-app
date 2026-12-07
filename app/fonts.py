"""Polices disponibles : celles déposées dans DATA_DIR/fonts et celles installées dans le conteneur."""
import os
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from . import config

EXT = {".ttf", ".otf"}
PREFERRED = ("LiberationSans-Bold", "DejaVuSans-Bold")


def _dirs() -> list[Path]:
    extra = [Path(p) for p in os.environ.get("FONT_DIRS", "").split(":") if p]
    return [config.DATA_DIR / "fonts", *extra, Path("/usr/share/fonts")]


def available() -> dict[str, str]:
    found: dict[str, str] = {}
    for d in _dirs():
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if f.suffix.lower() in EXT and f.stem not in found:
                found[f.stem] = str(f)
    return found


@lru_cache(maxsize=64)
def _load(path: str, size: int):
    return ImageFont.truetype(path, size)


def get(name: str | None, size: int):
    fonts = available()
    path = fonts.get(name or "")
    if not path:
        for p in PREFERRED:
            if p in fonts:
                path = fonts[p]
                break
    if path:
        return _load(path, size)
    return ImageFont.load_default(size)
