"""Score de qualité et recommandations (reprise de MyMediaLibrary, projet de Guillaume, licence MIT : backend/scoring.py
et defaults/recommendation_defaults.py ; cadrage du 23 décembre 2026).

Score de 0 à 100, calculé sur chaque fichier analysé (ou la fiche lue par le serveur multimédia pour un film non
analysé) : vidéo (résolution, codec, HDR), audio (codec, canaux), langues (MULTI, VF, VO), taille (cohérente, trop
grande, trop petite). Chaque partie est ramenée à son maximum puis pondérée (poids réglables). Une saison : la moyenne
de ses épisodes ; une série : la moyenne de tous ses épisodes (les saisons pondérées par leur nombre d'épisodes).
Taille : la taille maximale de Réglages › Analyse des fichiers ; trop petite sous le quart de cette taille.

Recommandations : règles par type (qualité, place, langues, données, séries), chacune activable avec ses seuils ;
une par groupe (la plus grave), trois au plus par titre.
"""
import copy

from . import config
from .i18n import tr

PARTS = ("video", "audio", "languages", "size")
# Barème de MyMediaLibrary, aux valeurs de Postero (analysis.py). « unknown » : valeur inconnue ou hors barème.
DEFAULT: dict = {
    "weights": {"video": 50, "audio": 20, "languages": 15, "size": 15},
    "res": {"4K": 25, "1080p": 20, "720p": 10, "SD": 5, "unknown": 8},
    "vcodec": {"AV1": 15, "H.265": 15, "H.264": 10, "old": 3, "unknown": 6},
    "hdr": {"Dolby Vision": 10, "HDR10+": 8, "HDR10": 5, "HLG": 5, "SDR": 0, "unknown": 0},
    "acodec": {"atmos": 20, "DTS-HD": 18, "DTS": 15, "E-AC3": 12, "AC3": 10, "AAC": 6, "MP3": 3, "unknown": 8},
    "ch": {"7.1": 10, "5.1": 8, "2.0": 5, "1.0": 3, "unknown": 2},
    "langs": {"MULTI": 15, "VF": 10, "VO": 5, "unknown": 3},
    "size": {"ok": 15, "over": 8, "under": 5, "unknown": 5},
}
TABLES = ("res", "vcodec", "hdr", "acodec", "ch", "langs", "size")
OLD_CODECS = {"MPEG-2", "MPEG-4", "VC-1"}
UNDER = 0.25  # trop petite : moins du quart de la taille maximale (rapport moyen des repères de MyMediaLibrary)

# Règles de recommandation : type, priorité, gravité, groupe (une seule par groupe et par titre), seuils réglables.
TYPES = ("quality", "space", "languages", "data", "series")
RULES: dict[str, dict] = {
    "very_low_score": {"type": "quality", "prio": 3, "sev": 2, "group": "score_low", "params": {"score": 40}},
    "low_score": {"type": "quality", "prio": 2, "sev": 1, "group": "score_low", "params": {"score": 60}},
    "old_codec_hd": {"type": "quality", "prio": 2, "sev": 1},
    "poor_audio_channels_hd": {"type": "quality", "prio": 2, "sev": 1},
    "large_720p": {"type": "space", "prio": 2, "sev": 1, "group": "large_720p", "params": {"gb": 8}},
    "very_large_720p": {"type": "space", "prio": 3, "sev": 2, "group": "large_720p", "params": {"gb": 12}},
    "large_1080p": {"type": "space", "prio": 2, "sev": 1, "group": "large_1080p", "params": {"gb": 15}},
    "very_large_1080p": {"type": "space", "prio": 3, "sev": 2, "group": "large_1080p", "params": {"gb": 25}},
    "large_4k": {"type": "space", "prio": 2, "sev": 1, "group": "large_4k", "params": {"gb": 50}},
    "very_large_4k": {"type": "space", "prio": 3, "sev": 2, "group": "large_4k", "params": {"gb": 80}},
    "old_codec_large": {"type": "space", "prio": 2, "sev": 1, "params": {"gb": 8}},
    "high_bitrate_1080p": {"type": "space", "prio": 2, "sev": 1, "params": {"mbps": 25}},
    "high_bitrate_4k": {"type": "space", "prio": 2, "sev": 1, "params": {"mbps": 60}},
    "no_french_audio": {"type": "languages", "prio": 3, "sev": 1},
    "vo_only": {"type": "languages", "prio": 2, "sev": 1},
    "vo_without_french_subs": {"type": "languages", "prio": 2, "sev": 1},
    "missing_res": {"type": "data", "prio": 3, "sev": 2},
    "missing_vcodec": {"type": "data", "prio": 3, "sev": 2},
    "missing_acodec": {"type": "data", "prio": 2, "sev": 1},
    "missing_ch": {"type": "data", "prio": 2, "sev": 1},
    "missing_langs": {"type": "data", "prio": 2, "sev": 1},
    "missing_size": {"type": "data", "prio": 3, "sev": 2},
    "season_res": {"type": "series", "prio": 2, "sev": 1},
    "season_vcodec": {"type": "series", "prio": 2, "sev": 1},
    "season_ch": {"type": "series", "prio": 2, "sev": 1},
    "season_langs": {"type": "series", "prio": 2, "sev": 1},
    "season_low_score": {"type": "series", "prio": 2, "sev": 2, "params": {"delta": 20}},
    "season_large": {"type": "series", "prio": 2, "sev": 1, "params": {"ratio": 2}},
}
TYPE_RANK = {"data": 5, "quality": 4, "space": 3, "languages": 2, "series": 1}
PER_TITLE = 3
LIMITS = {"score": (1, 100), "gb": (0.1, 1000), "mbps": (1, 500), "delta": (1, 100), "ratio": (1.1, 20)}


# --- réglages -------------------------------------------------------------------------------------------------------
def defaults() -> dict:
    return copy.deepcopy(DEFAULT)


def rule_defaults() -> dict:
    return {k: {"on": True, **r.get("params", {})} for k, r in RULES.items()}


def _num(v, lo, hi):
    try:
        x = round(float(str(v).replace(",", ".")), 2)
    except (TypeError, ValueError):
        return None
    return x if lo <= x <= hi else None


def clean_points(value) -> dict:
    """Barème : seulement les tables et les valeurs connues, de 0 à 100 points (poids : 0 à 100)."""
    out = defaults()
    src = value if isinstance(value, dict) else {}
    for table in ("weights",) + TABLES:
        given = src.get(table) if isinstance(src.get(table), dict) else {}
        for k in out[table]:
            if k in given:
                x = _num(given[k], 0, 100)
                if x is not None:
                    out[table][k] = int(x) if x == int(x) else x
    if not sum(out["weights"].values()):
        out["weights"] = dict(DEFAULT["weights"])
    return out


def clean_rules(value) -> dict:
    """Règles : activée ou non, et leurs seuils dans leurs bornes ; une valeur refusée garde celle par défaut."""
    out = rule_defaults()
    src = value if isinstance(value, dict) else {}
    for rid, cur in out.items():
        given = src.get(rid) if isinstance(src.get(rid), dict) else {}
        if "on" in given:
            cur["on"] = bool(given["on"])
        for p in RULES[rid].get("params", {}):
            if p in given:
                x = _num(given[p], *LIMITS[p])
                if x is not None:
                    cur[p] = int(x) if x == int(x) else x
    return out


# --- score ----------------------------------------------------------------------------------------------------------
def _key_vcodec(v):
    if not v:
        return "unknown"
    return v if v in ("AV1", "H.265", "H.264") else "old" if v in OLD_CODECS else "unknown"


def _key_acodec(v, atmos=False):
    if atmos or v == "TrueHD":
        return "atmos"
    if not v:
        return "unknown"
    if v.startswith("DTS-HD"):
        return "DTS-HD"
    if v in ("MP2", "MP3"):
        return "MP3"
    return v if v in ("DTS", "E-AC3", "AC3", "AAC") else "unknown"


def _key_hdr(v, res):
    if v == "HDR":
        return "HDR10"  # HDR sans précision : comme MyMediaLibrary (drapeau HDR seul)
    if v in DEFAULT["hdr"]:
        return v
    return "SDR" if res else "unknown"


def size_status(size, res, vcodec, kind: str, targets: dict) -> tuple[str, float | None]:
    """« ok », « over » (au-delà de la taille réglée), « under » (sous le quart) ou « unknown » ; et la taille réglée.
    Un codec sans taille réglée (MPEG-4…) prend celle de H.264 à la même résolution."""
    cells = (targets or {}).get(kind) or {}
    gb = cells.get(f"{res}|{vcodec}")
    if gb is None:
        gb = cells.get(f"{res}|H.264")
    if gb is None or not size:
        return "unknown", gb
    if size > gb * 1e9:
        return "over", gb
    return ("under" if size < gb * 1e9 * UNDER else "ok"), gb


def _pts(points: dict, table: str, key: str) -> float:
    t = points[table]
    return float(t.get(key, t.get("unknown", 0)))


def _max(points: dict, *tables) -> float:
    return sum(max(points[t].values()) for t in tables)


def of_file(t: dict, size, kind: str, points: dict, targets: dict) -> dict:
    """Score d'une fiche technique (fichier analysé ou fiche du serveur) : total sur 100 et détail par partie."""
    res, vc = t.get("res"), t.get("vcodec")
    from .analysis import langs_simple

    version = t.get("version") or langs_simple(t.get("langs"))
    status, _ = size_status(size, res, vc, kind, targets)
    d = {"res": _pts(points, "res", res or "unknown"), "vcodec": _pts(points, "vcodec", _key_vcodec(vc)),
         "hdr": _pts(points, "hdr", _key_hdr(t.get("hdr"), res)),
         "acodec": _pts(points, "acodec", _key_acodec(t.get("acodec"), t.get("atmos"))),
         "ch": _pts(points, "ch", t.get("ch") or "unknown"), "langs": _pts(points, "langs", version or "unknown"),
         "size": _pts(points, "size", status)}
    return _total(d, points) | {"size_status": status}


def _total(d: dict, points: dict) -> dict:
    parts = {"video": (d["res"] + d["vcodec"] + d["hdr"], _max(points, "res", "vcodec", "hdr")),
             "audio": (d["acodec"] + d["ch"], _max(points, "acodec", "ch")),
             "languages": (d["langs"], _max(points, "langs")), "size": (d["size"], _max(points, "size"))}
    w = points["weights"]
    wsum = sum(w.values()) or 1
    total = sum((v / m if m else 0) * w[p] for p, (v, m) in parts.items()) * 100 / wsum
    return {"score": max(0, min(100, round(total))), "detail": {k: round(v, 1) for k, v in d.items()},
            "parts": {p: [round(v, 1), m] for p, (v, m) in parts.items()}}


def average(scores: list[dict], points: dict) -> dict | None:
    """Moyenne de plusieurs fichiers (épisodes d'une saison ou d'une série) : chaque critère moyenné."""
    if not scores:
        return None
    d = {k: sum(s["detail"][k] for s in scores) / len(scores) for k in scores[0]["detail"]}
    out = _total(d, points)
    out["score"] = max(0, min(100, round(sum(s["score"] for s in scores) / len(scores))))
    return out


def level(score) -> int | None:
    """Niveau 1 à 5 par tranches de 20 (MyMediaLibrary)."""
    if score is None:
        return None
    return 1 if score <= 20 else 2 if score <= 40 else 3 if score <= 60 else 4 if score <= 80 else 5


def settings(cfg: dict | None = None) -> tuple[dict, dict]:
    cfg = cfg or config.load()
    return clean_points(cfg.get("score_points")), clean_rules(cfg.get("score_rules"))


# --- recommandations ------------------------------------------------------------------------------------------------
# Textes : traduits à l'affichage (text()), la liste des titres étant gardée pour toutes les langues.
MSG = {
    "very_low_score": "Score de qualité très faible : chercher une version de meilleure qualité.",
    "low_score": "Score de qualité faible : vérifier si une meilleure version est disponible.",
    "old_codec_hd": "Vidéo {res} avec un ancien codec ({codec}) : chercher une version en H.265 ou AV1.",
    "poor_audio_channels_hd": "Audio {ch} seulement pour du {res} : chercher une piste multicanal.",
    "very_large": "Fichier {res} de {gb} Go, excessivement lourd : chercher une version plus légère.",
    "large": "Fichier {res} de {gb} Go, très lourd : chercher une version plus optimisée.",
    "old_codec_large": "Fichier de {gb} Go avec un ancien codec ({codec}) : chercher une version récente.",
    "high_bitrate": "Débit de {mbps} Mb/s, élevé pour du {res} : une version plus optimisée peut suffire.",
    "no_french_audio": "Aucune piste audio française : chercher une version avec audio français.",
    "vo_only": "Version originale seulement : vérifier si une version VF ou MULTI existe.",
    "vo_without_french_subs": "VO sans sous-titres français : en ajouter ou chercher une autre version.",
    "missing_res": "Résolution vidéo non détectée.",
    "missing_vcodec": "Codec vidéo non détecté.",
    "missing_acodec": "Codec audio non détecté.",
    "missing_ch": "Nombre de canaux audio non détecté.",
    "missing_langs": "Langues audio non détectées.",
    "missing_size": "Taille du fichier non détectée.",
    "season_low_score": "Saison {season} : score de {score}, bien plus bas que la moyenne des autres ({avg}).",
    "season_low_score+": "Saisons {seasons} : score bien plus bas que le reste de la série.",
    "season_large": "Saison {season} : {gb} Go, environ {ratio} fois la moyenne des autres saisons.",
    "season_large+": "Saisons {seasons} : bien plus lourdes que les autres.",
    "season_value": "Saison {season} en {value} alors que la plupart de la série est en {dominant}.",
    "season_value+": "Saisons {seasons} différentes du reste de la série {what} ({dominant} pour la plupart).",
}
WHAT = {"season_res": "en résolution", "season_vcodec": "en codec vidéo", "season_ch": "en canaux audio",
        "season_langs": "en langues audio"}


def _gb(size) -> float:
    return (size or 0) / 1e9


def _fmt(x) -> str:
    x = round(float(x), 1)
    return str(int(x)) if x == int(x) else str(x)


def _rec(rid: str, msg: str | None = None, **args) -> dict:
    r = RULES[rid]
    return {"id": rid, "type": r["type"], "prio": r["prio"], "sev": r["sev"], "group": r.get("group", rid),
            "msg": msg or rid, "args": args}


def text(rec: dict) -> str:
    """Texte d'une recommandation, dans la langue de la requête."""
    args = dict(rec.get("args") or {})
    if "what" in args:
        args["what"] = tr(WHAT[args["what"]])
    return tr(MSG[rec["msg"]], **args)


def title_recs(t: dict, rules: dict, kind: str) -> list[dict]:
    """Recommandations d'un titre d'après sa fiche (valeurs dominantes) : t a res, vcodec, acodec, ch, version, langs
    (codes), subs (codes, None : inconnus), size (fichier, films seulement), bitrate (le plus haut), score.
    Chaque famille de règles a sa fonction (audit QUAL-04) ; l'ordre des recommandations reste le même."""
    def on(rid):
        return rules.get(rid, {}).get("on")

    def p(rid, k):
        return rules[rid][k]
    out = _recs_quality(t, on, p)
    if kind == "movie" and _gb(t.get("size")):
        out += _recs_size(t, on, p)
    out += _recs_bitrate(t, on, p) + _recs_language(t, on) + _recs_missing(t, on)
    return out


def _recs_quality(t: dict, on, p) -> list[dict]:
    """Score bas, ancien codec en HD, son pauvre en HD."""
    res, vc, sc, out = t.get("res"), t.get("vcodec"), t.get("score"), []
    if sc is not None:
        out += [_rec(rid) for rid in ("very_low_score", "low_score") if on(rid) and sc < p(rid, "score")]
    if on("old_codec_hd") and res in ("720p", "1080p", "4K") and vc in OLD_CODECS:
        out.append(_rec("old_codec_hd", res=res, codec=vc))
    if on("poor_audio_channels_hd") and res in ("1080p", "4K") and t.get("ch") in ("1.0", "2.0"):
        out.append(_rec("poor_audio_channels_hd", ch=t["ch"], res=res))
    return out


def _recs_size(t: dict, on, p) -> list[dict]:
    """Films : fichier lourd (ou très lourd) pour sa résolution, ancien codec lourd."""
    res, vc, gb, out = t.get("res"), t.get("vcodec"), _gb(t.get("size")), []
    for small, big, r in (("large_720p", "very_large_720p", "720p"), ("large_1080p", "very_large_1080p", "1080p"),
                          ("large_4k", "very_large_4k", "4K")):
        if res != r:
            continue
        if on(big) and gb > p(big, "gb"):
            out.append(_rec(big, "very_large", res=res, gb=_fmt(gb)))
        elif on(small) and gb > p(small, "gb"):
            out.append(_rec(small, "large", res=res, gb=_fmt(gb)))
    if on("old_codec_large") and vc in OLD_CODECS and gb > p("old_codec_large", "gb"):
        out.append(_rec("old_codec_large", gb=_fmt(gb), codec=vc))
    return out


def _recs_bitrate(t: dict, on, p) -> list[dict]:
    res, mbps = t.get("res"), (t.get("bitrate") or 0) / 1e6
    return [_rec(rid, "high_bitrate", mbps=_fmt(mbps), res=res)
            for rid, r in (("high_bitrate_1080p", "1080p"), ("high_bitrate_4k", "4K")) if on(rid) and res == r and mbps > p(rid, "mbps")]


def _recs_language(t: dict, on) -> list[dict]:
    langs, subs, version, out = t.get("langs") or set(), t.get("subs"), t.get("version"), []
    if on("no_french_audio") and langs and "fr" not in langs:
        out.append(_rec("no_french_audio"))
    if on("vo_only") and version == "VO":
        out.append(_rec("vo_only"))
    if on("vo_without_french_subs") and version == "VO" and subs and "none" not in subs and "fr" not in subs:
        out.append(_rec("vo_without_french_subs"))
    return out


def _recs_missing(t: dict, on) -> list[dict]:
    out = [_rec(rid) for rid, key in (("missing_res", "res"), ("missing_vcodec", "vcodec"), ("missing_acodec", "acodec"),
                                       ("missing_ch", "ch"), ("missing_langs", "version")) if on(rid) and not t.get(key)]
    if on("missing_size") and t.get("analysed") and not t.get("total"):
        out.append(_rec("missing_size"))
    return out


def season_recs(seasons: list[dict], rules: dict) -> list[dict]:
    """Recommandations d'une série d'après ses saisons (valeurs dominantes, score, taille) : une saison différente du
    reste, au score bien plus bas, ou bien plus lourde ; les saisons d'une même règle réunies en une recommandation."""
    from .analysis import dominant

    on = lambda rid: rules.get(rid, {}).get("on")  # noqa: E731
    seasons = [s for s in seasons if s.get("season") is not None]
    if len(seasons) < 2:
        return []
    found: dict[str, list] = {}
    for rid, key in (("season_res", "res"), ("season_vcodec", "vcodec"), ("season_ch", "ch"), ("season_langs", "version")):
        if not on(rid):
            continue
        dom = dominant(s.get(key) for s in seasons)
        for s in seasons:
            if dom and s.get(key) and s[key] != dom:
                found.setdefault(rid, []).append((s["season"], s[key], dom))
    scored = [(s["season"], s["score"]) for s in seasons if s.get("score") is not None]
    for sn, sc in scored:
        others = [x for n, x in scored if n != sn]
        if on("season_low_score") and others and sum(others) / len(others) - sc >= rules["season_low_score"]["delta"]:
            found.setdefault("season_low_score", []).append((sn, sc, round(sum(others) / len(others))))
    sized = [(s["season"], s.get("size") or 0) for s in seasons if s.get("size")]
    for sn, size in sized:
        others = [x for n, x in sized if n != sn]
        if on("season_large") and others and size >= sum(others) / len(others) * rules["season_large"]["ratio"]:
            found.setdefault("season_large", []).append((sn, size, sum(others) / len(others)))
    out = []
    for rid, rows in found.items():
        nums = ", ".join(str(r[0]) for r in rows)
        many = len(rows) > 1
        if rid == "season_low_score":
            rec = _rec(rid, rid + "+", seasons=nums) if many else _rec(rid, season=nums, score=rows[0][1], avg=rows[0][2])
        elif rid == "season_large":
            rec = _rec(rid, rid + "+", seasons=nums) if many else \
                _rec(rid, season=nums, gb=_fmt(_gb(rows[0][1])), ratio=_fmt(rows[0][1] / rows[0][2]))
        else:
            rec = _rec(rid, "season_value+", seasons=nums, what=rid, dominant=rows[0][2]) if many else \
                _rec(rid, "season_value", season=nums, value=rows[0][1], dominant=rows[0][2])
        rec["seasons"] = [r[0] for r in rows]
        out.append(rec)
    return out


def pick(recs: list[dict]) -> list[dict]:
    """Une recommandation par groupe (la plus grave), puis les trois premières (priorité, type, gravité)."""
    rank = lambda r: (r["prio"], TYPE_RANK[r["type"]], r["sev"])  # noqa: E731
    best: dict[str, dict] = {}
    for r in recs:
        if r["group"] not in best or rank(r) > rank(best[r["group"]]):
            best[r["group"]] = r
    return sorted(best.values(), key=rank, reverse=True)[:PER_TITLE]


# --- un titre -------------------------------------------------------------------------------------------------------
def for_title(it: dict, files: list[dict], raw: dict | None, arr_size, points: dict, rules: dict, targets: dict) -> dict | None:
    """Score et recommandations d'un film ou d'une série. files : ses fichiers (path, size, tech) ; raw : la fiche du
    serveur multimédia (films sans analyse) ; arr_size : la taille donnée par Radarr ou Sonarr. None : rien de connu."""
    from . import analysis
    from .stats import season_episode

    kind = "movie" if it["type"] == "Movie" else "episode"
    done = [f for f in files if f.get("tech") and "error" not in f["tech"]]
    if done:
        per = []
        for f in done:
            s = of_file(f["tech"], f.get("size"), kind, points, targets)
            sn = season_episode(f["path"])[0] if kind == "episode" else None
            per.append((sn, f, s))
        total = average([s for _, _, s in per], points)
        if len(per) == 1:
            total["size_status"] = per[0][2]["size_status"]
        techs = [f["tech"] for f in done]
        t = {k: analysis.dominant(x.get(k) for x in techs) for k in ("res", "vcodec", "acodec", "ch")}
        t["version"] = analysis.dominant(analysis.langs_simple(x.get("langs")) for x in techs)
        t["langs"] = set().union(*(analysis.lang_codes(x.get("langs")) for x in techs))
        t["subs"] = set().union(*(analysis.lang_codes(x.get("subs")) for x in techs)) or {"none"}
        t["bitrate"] = max((x.get("bitrate") or 0 for x in techs), default=0)
        t["size"] = max((f.get("size") or 0 for f in done), default=0) if kind == "movie" else None
        t["analysed"], t["total"] = True, sum(f.get("size") or 0 for f in files)
        seasons = []
        if kind == "episode":
            groups: dict = {}
            for sn, f, s in per:
                groups.setdefault(sn, []).append((f, s))
            for sn, g in sorted(groups.items(), key=lambda x: (x[0] is None, x[0] or 0)):
                ts = [f["tech"] for f, _ in g]
                avg = average([s for _, s in g], points)
                seasons.append({"season": sn, "score": avg["score"], "level": level(avg["score"]), "parts": avg["parts"],
                                "size": sum(f.get("size") or 0 for f, _ in g), "count": len(g),
                                **{k: analysis.dominant(x.get(k) for x in ts) for k in ("res", "vcodec", "ch")},
                                "version": analysis.dominant(analysis.langs_simple(x.get("langs")) for x in ts)})
    elif raw:
        total = of_file(raw, arr_size if kind == "movie" else None, kind, points, targets)
        t = {k: raw.get(k) for k in ("res", "vcodec", "acodec", "ch")}
        t["version"] = analysis.langs_simple(raw.get("langs"))
        t["langs"], t["subs"], t["bitrate"] = analysis.lang_codes(raw.get("langs")), None, 0
        t["size"] = arr_size if kind == "movie" else None
        seasons = []
    else:
        return None
    t["score"] = total["score"]
    recs = title_recs(t, rules, "movie" if kind == "movie" else "series") + season_recs(seasons, rules)
    return {"score": total["score"], "level": level(total["score"]), "parts": total["parts"], "detail": total["detail"],
            "size_status": total.get("size_status"), "seasons": seasons, "recs": pick(recs)}
