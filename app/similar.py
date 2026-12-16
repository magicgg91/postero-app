"""Ressemblance des affiches proposées avec celles déjà posées (choix de Guillaume du 16 décembre 2026).

But : garder une médiathèque homogène en mettant en tête les affiches qui ressemblent le plus à celles déjà posées.
- Références : la miniature « après » du journal (200 × 300, déjà sur le disque) de la dernière affiche posée de
  chaque titre, si elle n'a pas été annulée. Pour une saison : l'affiche de la série et les saisons déjà posées ;
  sinon les titres de la même médiathèque ; moins de 5 : toute la médiathèque de Postero. Le titre lui-même n'en
  fait jamais partie.
- Empreinte d'une image (Pillow seul, quelques millisecondes) : les bords sont retirés (cadres), puis teintes
  dominantes (12 teintes et la part de gris), histogramme de la lumière (8 cases), lumière moyenne, contraste et
  saturation, et composition (lumière moyenne de 4 × 6 cases).
- Score d'une proposition : 0 à 100, d'après la distance moyenne à ses 3 références les plus proches (une
  médiathèque peut avoir plusieurs styles).
- Propositions : la miniature w92 de TMDB, ou l'aperçu de Fanart.tv, lue une seule fois ; les empreintes sont
  gardées dans la base (l'image d'une adresse TMDB ou Fanart.tv ne change pas). ThePosterDB n'est jamais lu ici.
"""
import io
import logging
import math
from concurrent.futures import ThreadPoolExecutor

import httpx
from PIL import Image

from . import db, fanart
from .images import open_image
from .tmdb import IMG, PATH_RE

log = logging.getLogger("postero")

GRID = (4, 6)  # composition : 4 × 6 cases
SIDE = (32, 48)  # image réduite pour l'empreinte
K = 3  # références les plus proches prises en compte
MIN_REFS = 5  # en dessous, toutes les médiathèques servent de référence
MAX_REFS = 400  # les plus récentes
MAX_CANDS = 60  # propositions classées par appel
NEAR = 5  # références montrées dans la fiche
WEIGHTS = (0.35, 0.25, 0.25, 0.15)  # teintes, lumière, composition, ton (lumière moyenne, contraste, saturation)
SIG_VERSION = 1  # change avec la forme de l'empreinte : les anciennes, gardées dans la base, sont alors ignorées
_mem: dict[str, list] = {}  # empreintes déjà lues (la base les garde aussi)


# --- empreinte -------------------------------------------------------------------
def signature(data: bytes) -> list[float]:
    im = open_image(io.BytesIO(data))
    im.draft("RGB", (SIDE[0] * 2, SIDE[1] * 2))
    im = im.convert("RGB")
    w, h = im.size
    im = im.crop((round(w * .06), round(h * .06), round(w * .94), round(h * .94))).resize(SIDE, Image.BILINEAR)
    raw = im.tobytes()
    n = SIDE[0] * SIDE[1]
    hue, neutral, lum, ls, sat_sum = [0.0] * 12, 0.0, [0.0] * 8, [], 0.0
    for i in range(0, len(raw), 3):
        r, g, b = raw[i] / 255, raw[i + 1] / 255, raw[i + 2] / 255
        mx, mn = max(r, g, b), min(r, g, b)
        light = (mx + mn) / 2
        sat = 0.0 if mx == mn else (mx - mn) / (1 - abs(2 * light - 1) or 1)
        if mx == mn:
            hh = 0.0
        elif mx == r:
            hh = ((g - b) / (mx - mn)) % 6
        elif mx == g:
            hh = (b - r) / (mx - mn) + 2
        else:
            hh = (r - g) / (mx - mn) + 4
        weight = sat * min(1.0, 4 * min(light, 1 - light))  # part de couleur franche du point
        hue[int(hh * 2) % 12] += weight
        neutral += 1 - weight
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        ls.append(y)
        lum[min(7, int(y * 8))] += 1
        sat_sum += sat
    mean = sum(ls) / n
    std = math.sqrt(sum((x - mean) ** 2 for x in ls) / n)
    cw, ch = SIDE[0] // GRID[0], SIDE[1] // GRID[1]
    grid = [sum(ls[(gy * ch + y) * SIDE[0] + gx * cw + x] for y in range(ch) for x in range(cw)) / (cw * ch)
            for gy in range(GRID[1]) for gx in range(GRID[0])]
    out = [v / n for v in hue] + [neutral / n] + [v / n for v in lum] + [mean, std, sat_sum / n] + grid
    return [round(v, 4) for v in out]


def distance(a: list, b: list) -> float:
    """0 (identiques) à 1 (tout opposées)."""
    d_hue = sum(abs(x - y) for x, y in zip(a[:13], b[:13], strict=True)) / 2
    d_lum = sum(abs(x - y) for x, y in zip(a[13:21], b[13:21], strict=True)) / 2
    d_tone = min(1.0, sum(abs(x - y) for x, y in zip(a[21:24], b[21:24], strict=True)))
    g = len(a) - 24
    d_grid = math.sqrt(sum((x - y) ** 2 for x, y in zip(a[24:], b[24:], strict=True)) / g) if g else 0.0
    w = WEIGHTS
    return w[0] * d_hue + w[1] * d_lum + w[2] * d_grid + w[3] * d_tone


def score(sig: list, refs: list[list]) -> int:
    ds = sorted(distance(sig, r) for r in refs)[:K]
    return round(100 * (1 - sum(ds) / len(ds)) ** 2) if ds else 0


# --- références -------------------------------------------------------------------
def references(it: dict, by_id: dict, poses: list[dict] | None = None) -> dict:
    """Affiches posées qui servent de modèle pour ce titre : {scope, library, refs: [(id du journal, empreinte)]}.
    scope : « series » (saison : la série et ses saisons), « library » (même médiathèque) ou « all »."""
    from .posters import _thumb_path
    poses = db.active_poses() if poses is None else poses
    mine = [p for p in poses if p["item_id"] != it["id"] and p["item_id"] in by_id]
    scope, chosen = "all", []
    if it["type"] == "Season" and it.get("parent_id"):
        sid = it["parent_id"]
        chosen = [p for p in mine if p["item_id"] == sid or by_id[p["item_id"]].get("parent_id") == sid]
        scope = "series"
    if not chosen:
        chosen = [p for p in mine if by_id[p["item_id"]]["library"] == it.get("library")]
        scope = "library"
        if len(chosen) < MIN_REFS:
            chosen, scope = mine, "all"
    files = [(p, _thumb_path(p, "after")) for p in chosen]
    files = [(p, f) for p, f in files if f.is_file()][:MAX_REFS]
    sigs = _sigs({f"ref:{f.name}": f for _, f in files}, read=lambda f: f.read_bytes())
    refs = [(p["id"], sigs[f"ref:{f.name}"]) for p, f in files if f"ref:{f.name}" in sigs]
    return {"scope": scope if refs else "none", "library": it.get("library"), "refs": refs}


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
    r = httpx.get(url, timeout=15)
    r.raise_for_status()
    return r.content


def _sigs(todo: dict, read) -> dict[str, list]:
    """Empreintes des clés demandées : mémoire, base, sinon lues (read(valeur) donne l'image), 4 à la fois."""
    out = {k: _mem[k] for k in todo if k in _mem}
    missing = [k for k in todo if k not in out]
    if missing:
        v = f"{SIG_VERSION}:"
        stored = {k[len(v):]: s for k, s in db.sig_get([v + k for k in missing]).items()}
        out.update(stored)
        _mem.update(stored)
        missing = [k for k in missing if k not in stored]
    if missing:
        def one(k):
            try:
                return k, signature(read(todo[k]))
            except (OSError, ValueError, httpx.HTTPError, Image.DecompressionBombError) as e:
                log.info("ressemblance : image illisible %s (%s)", k, type(e).__name__)
                return k, None
        with ThreadPoolExecutor(4) as ex:
            new = {k: s for k, s in ex.map(one, missing) if s}
        db.sig_set({f"{SIG_VERSION}:{k}": s for k, s in new.items()})
        _mem.update(new)
        out.update(new)
    if len(_mem) > 20000:
        _mem.clear()
    return out


def rank(it: dict, by_id: dict, cands: list[tuple[str, str]], poses: list[dict] | None = None,
         refs: dict | None = None) -> dict:
    """Scores des propositions (source, ref) pour ce titre : {scores: {ref: 0-100}, scope, library, count, near}.
    near : les références les plus proches de la meilleure proposition (identifiants du journal)."""
    refs = refs or references(it, by_id, poses)
    base = {"scope": refs["scope"], "library": refs["library"], "count": len(refs["refs"]), "scores": {}, "near": []}
    if not refs["refs"]:
        return base
    keys = {}
    for source, ref in cands[:MAX_CANDS]:
        k = cand_key(source, ref)
        if k:
            keys[k] = ref
    sigs = _sigs({k: _small_url(k) for k in keys}, read=_fetch)
    ref_sigs = [s for _, s in refs["refs"]]
    scores = {keys[k]: score(s, ref_sigs) for k, s in sigs.items() if k in keys}
    base["scores"] = scores
    if scores:
        best = max(scores, key=scores.get)
        bs = next(s for k, s in sigs.items() if keys.get(k) == best)
        base["near"] = [hid for hid, _ in sorted(refs["refs"], key=lambda r: distance(bs, r[1]))[:NEAR]]
    return base
