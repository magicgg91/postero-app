"""Ressemblance des affiches proposées avec l'affiche actuelle du titre (choix de Guillaume du 16 décembre 2026 ;
d'abord avec les affiches posées sur les autres titres, abandonné le même jour : le % ne disait pas ce qu'on voyait).

But : retrouver en tête l'affiche actuelle (en meilleure qualité, sans texte…) et celles qui lui ressemblent.
- Référence : l'affiche actuelle du titre. Posée par Postero et toujours en place : son image d'origine, sans
  retouches (source TMDB ou Fanart.tv : la même petite image que les propositions, une proposition identique donne
  100 % ; sinon la miniature d'origine gardée à la pose, puis la miniature « après » du journal) ; sinon l'image du
  serveur (300 px, une requête, empreinte gardée tant que son étiquette ne change pas). Saison sans affiche :
  celle de la série. Pas d'affiche : pas de score.
- Empreinte d'une image (Pillow seul, quelques millisecondes) : les bords sont retirés, l'image réduite à 24 × 36,
  les couleurs passées en Lab (proches de l'œil). Palette (4 niveaux de lumière × 6 teintes et le gris, en
  répartition souple), disposition (couleur moyenne de 3 × 4 cases), structure (lumière de 8 × 12 cases, centrée
  réduite) et ton (lumière moyenne, contraste, couleur).
- Score d'une proposition : 0 à 100 d'après sa distance à la référence ; 100 : même image ; 0 : à partir d'une
  distance de 0,7, celle de deux affiches sans rapport (essais sur des images de test).
- Propositions : la miniature w92 de TMDB, ou l'aperçu de Fanart.tv, lue une seule fois ; les empreintes sont
  gardées dans la base (l'image d'une adresse TMDB ou Fanart.tv ne change pas). ThePosterDB n'est jamais lu ici.
"""
import io
import logging
import math
from concurrent.futures import ThreadPoolExecutor

import httpx
from PIL import Image

from . import db, fanart, tls
from .images import open_image
from .tmdb import IMG, PATH_RE

log = logging.getLogger("postero")

SIDE = (24, 36)  # image réduite pour l'empreinte
LAYOUT = (3, 4)  # disposition des couleurs : 3 × 4 cases
STRUCT = (8, 12)  # structure : lumière de 8 × 12 cases
HUES = 6
N_PAL = 4 * (HUES + 1)
N_LAY = LAYOUT[0] * LAYOUT[1] * 3
N_STR = STRUCT[0] * STRUCT[1]
WEIGHTS = (0.35, 0.3, 0.2, 0.15)  # palette, disposition, structure, ton
SCALE = 0.7  # distance qui donne 0 %
MAX_CANDS = 60  # propositions classées par appel
CUR_WIDTH = 300  # image du serveur lue pour l'affiche actuelle
SIG_VERSION = 2  # change avec la forme de l'empreinte : les anciennes, gardées dans la base, sont alors ignorées
_mem: dict[str, list] = {}  # empreintes déjà lues (la base les garde aussi)


# --- empreinte -------------------------------------------------------------------
def _lin(c: int) -> float:
    c /= 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


_LIN = [_lin(c) for c in range(256)]


def _f(t: float) -> float:
    return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116


def _lab(r: int, g: int, b: int) -> tuple[float, float, float]:
    """sRGB → Lab (D65)."""
    r, g, b = _LIN[r], _LIN[g], _LIN[b]
    fx = _f((0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047)
    fy = _f(0.2126 * r + 0.7152 * g + 0.0722 * b)
    fz = _f((0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _cells(vals: list[float], grid: tuple[int, int]) -> list[float]:
    w, h = SIDE
    cw, ch = w // grid[0], h // grid[1]
    return [sum(vals[(gy * ch + y) * w + gx * cw + x] for y in range(ch) for x in range(cw)) / (cw * ch)
            for gy in range(grid[1]) for gx in range(grid[0])]


def signature(data: bytes) -> list[float]:
    im = open_image(io.BytesIO(data))
    im.draft("RGB", (SIDE[0] * 4, SIDE[1] * 4))
    im = im.convert("RGB")
    w, h = im.size
    im = im.crop((round(w * .06), round(h * .06), round(w * .94), round(h * .94))).resize(SIDE, Image.BOX)
    raw = im.tobytes()
    labs = [_lab(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]
    n = len(labs)
    pal = [0.0] * N_PAL
    for light, a, b in labs:
        lv = min(max(light / 25 - 0.5, 0.0), 3.0)  # niveaux centrés sur 12,5, 37,5, 62,5 et 87,5
        l0 = int(lv)
        lw = lv - l0
        color = min(max((math.hypot(a, b) - 8) / 14, 0.0), 1.0)  # 8 : gris, 22 : couleur franche
        hv = (math.degrees(math.atan2(b, a)) % 360) / (360 / HUES)
        h0 = int(hv) % HUES
        hw = hv - int(hv)
        for li, wt in ((l0, 1 - lw), (min(l0 + 1, 3), lw)):
            base = li * (HUES + 1)
            pal[base + HUES] += wt * (1 - color)
            pal[base + h0] += wt * color * (1 - hw)
            pal[base + (h0 + 1) % HUES] += wt * color * hw
    lay = []
    for k in range(3):
        lay.append(_cells([c[k] for c in labs], LAYOUT))
    lay = [v for cell in zip(*lay, strict=True) for v in cell]
    ls = [c[0] for c in labs]
    st = _cells(ls, STRUCT)
    m = sum(st) / N_STR
    sd = math.sqrt(sum((v - m) ** 2 for v in st) / N_STR)
    st = [(v - m) / sd if sd > 2 else 0.0 for v in st]  # image unie : pas de structure
    mean = sum(ls) / n
    tone = [mean, math.sqrt(sum((v - mean) ** 2 for v in ls) / n), sum(math.hypot(a, b) for _, a, b in labs) / n]
    return [round(v, 3) for v in [v / n for v in pal] + lay + st + tone]


def parts(a: list, b: list) -> tuple[float, float, float, float]:
    """Distances de 0 à 1 : palette, disposition, structure, ton."""
    d_pal = 1 - sum(min(x, y) for x, y in zip(a[:N_PAL], b[:N_PAL], strict=True))
    la, lb = a[N_PAL:N_PAL + N_LAY], b[N_PAL:N_PAL + N_LAY]
    d_lay = min(1.0, sum(math.dist(la[i:i + 3], lb[i:i + 3]) for i in range(0, N_LAY, 3)) / (N_LAY / 3) / 50)
    sa, sb = a[N_PAL + N_LAY:-3], b[N_PAL + N_LAY:-3]
    if any(sa) and any(sb):
        d_str = (1 - max(-1.0, min(1.0, sum(x * y for x, y in zip(sa, sb, strict=True)) / N_STR))) / 2
    else:
        d_str = 0.0 if not any(sa) and not any(sb) else 0.5
    ta, tb = a[-3:], b[-3:]
    d_tone = min(1.0, abs(ta[0] - tb[0]) / 50 + abs(ta[1] - tb[1]) / 40 + abs(ta[2] - tb[2]) / 40)
    return max(0.0, d_pal), d_lay, d_str, d_tone


def distance(a: list, b: list) -> float:
    """0 (identiques) à 1 (tout opposées) ; empreintes d'une autre forme : 1."""
    if len(a) != len(b):
        return 1.0
    return sum(w * d for w, d in zip(WEIGHTS, parts(a, b), strict=True))


def score(sig: list, ref: list) -> int:
    """Ressemblance avec la référence : 100 même image, 0 sans rapport."""
    return round(100 * max(0.0, 1 - distance(sig, ref) / SCALE))


# --- référence : l'affiche actuelle ------------------------------------------------
def _pose_image(h: dict):
    """(clé, lecture) de l'image d'origine d'une affiche posée par Postero, ou None."""
    from .posters import _thumb_path
    kind, _, ref = (h.get("source") or "").partition(":")
    key = cand_key(kind, ref)
    if key:
        url = _small_url(key)
        return key, lambda: _fetch(url)
    for which in ("source", "before" if kind == "emby" else None, "after"):
        if which:
            f = _thumb_path(h, which)
            if f.is_file():
                return f"ref:{f.name}", f.read_bytes
    return None


def _current(it: dict, cfg: dict):
    """(clé, lecture) de l'affiche actuelle d'un titre, ou None s'il n'en a pas."""
    if not it.get("has_primary"):
        return None
    hist = db.active_history(it["id"])
    if hist:  # posée par Postero, sauf si le serveur l'a remplacée depuis (« À reposer », gardée celle du serveur)
        w = db.watches().get(it["id"])
        if not (w and w["hid"] == hist[0]["id"] and w["state"] in ("replaced", "kept")):
            r = _pose_image(hist[0])
            if r:
                return r

    def read() -> bytes:
        from . import deps
        srv, rid = deps.server_for(it["id"], cfg)
        return srv.get_image(rid, "Primary", CUR_WIDTH)[0]
    return f"cur:{it['id']}:{it.get('ptag') or ''}", read


def reference(it: dict, by_id: dict, cfg: dict) -> dict:
    """Image comparée aux propositions : {scope, sig}. scope : « current » (l'affiche du titre), « series »
    (saison sans affiche : celle de la série) ou « none »."""
    series = by_id.get(it.get("parent_id")) if it["type"] == "Season" else None
    for scope, x in (("current", it), ("series", series)):
        cur = _current(x, cfg) if x else None
        if cur:
            key, read = cur
            sig = (_sigs({key: read}) if key.split(":")[-1] else {key: _try_sig(key, read)}).get(key)
            if sig:
                return {"scope": scope, "sig": sig}
    return {"scope": "none", "sig": None}


# --- propositions -----------------------------------------------------------------
def cand_key(source: str, ref: str) -> str | None:
    """Clé d'une proposition dont on sait lire une petite image, ou None (référence refusée)."""
    if source == "tmdb" and PATH_RE.match(ref):
        return f"tmdb:{ref}"
    if source == "fanart" and fanart.URL_RE.match(ref):
        return f"fanart:{ref}"
    return None


def _small_url(key: str) -> str:
    kind, ref = key.split(":", 1)
    return f"{IMG}w92{ref}" if kind == "tmdb" else ref.replace("/fanart/", "/preview/", 1)


def _fetch(url: str) -> bytes:
    r = httpx.get(url, verify=tls.CONTEXT, timeout=15)
    r.raise_for_status()
    return r.content


def _try_sig(key: str, read) -> list | None:
    try:
        return signature(read())
    except (OSError, ValueError, httpx.HTTPError, Image.DecompressionBombError) as e:
        log.info("ressemblance : image illisible %s (%s)", key, type(e).__name__)
        return None


def _sigs(todo: dict) -> dict[str, list]:
    """Empreintes des clés demandées : mémoire, base, sinon lues (todo[clé]() donne l'image), 4 à la fois."""
    out = {k: _mem[k] for k in todo if k in _mem}
    missing = [k for k in todo if k not in out]
    if missing:
        v = f"{SIG_VERSION}:"
        stored = {k[len(v):]: s for k, s in db.sig_get([v + k for k in missing]).items()}
        out.update(stored)
        _mem.update(stored)
        missing = [k for k in missing if k not in stored]
    if missing:
        with ThreadPoolExecutor(4) as ex:
            new = {k: s for k, s in ex.map(lambda k: (k, _try_sig(k, todo[k])), missing) if s}
        db.sig_set({f"{SIG_VERSION}:{k}": s for k, s in new.items()})
        _mem.update(new)
        out.update(new)
    if len(_mem) > 20000:
        _mem.clear()
    return out


def rank(it: dict, by_id: dict, cands: list[tuple[str, str]], cfg: dict) -> dict:
    """Scores des propositions (source, ref) pour ce titre : {scope, scores: {ref: 0-100}}."""
    ref = reference(it, by_id, cfg)
    out = {"scope": ref["scope"], "scores": {}}
    if not ref["sig"]:
        return out
    keys = {}
    for source, r in cands[:MAX_CANDS]:
        k = cand_key(source, r)
        if k:
            keys[k] = r
    sigs = _sigs({k: (lambda u=_small_url(k): _fetch(u)) for k in keys})
    out["scores"] = {keys[k]: score(s, ref["sig"]) for k, s in sigs.items() if k in keys}
    return out
