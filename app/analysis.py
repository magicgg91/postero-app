"""Analyse des fichiers et données des statistiques (reprise de MyMediaLibrary, projet de Guillaume, licence MIT).

Deux sources, la meilleure gagne pour chaque titre :
- les flux lus par le scan dans le serveur multimédia (films seulement : résolution, codecs, langues audio), avec la
  taille donnée par Radarr ou Sonarr ;
- l'analyse des fichiers par ffprobe, option de Réglages › Analyse des fichiers : chaque fichier vidéo du dossier d'un
  film ou d'une série, trouvé par la correspondance de chemins (la même que pour poser les affiches). Seuls les fichiers
  nouveaux ou modifiés (taille ou date) sont relus ; rien n'est jamais écrit dans la médiathèque.
"""
import contextvars
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config, db, paths
from .errors import UserError
from .i18n import tr

log = logging.getLogger(__name__)

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".mov", ".wmv", ".m4v", ".ts", ".m2ts", ".mpg", ".mpeg", ".flv", ".webm"}
PROBE_TIMEOUT = 60
WORKERS = 2
BATCH, BATCH_S = 500, 10  # fiches lues gardées par paquets de 500, au plus toutes les 10 s
LOCK = threading.Lock()
TECH_V = 4  # version des fiches : 2 ajoute canaux audio, Atmos et HDR10+ ; 3 corrige la résolution (1800 × 1080) ; 4 garde les valeurs brutes et toutes les pistes (« Détail de l'analyse ») ; les fiches plus anciennes sont relues une fois
STATE: dict = {"running": False, "phase": "", "done": 0, "total": 0}  # phase : list (titres parcourus), probe (fichiers lus)

# --- valeurs lisibles (règles de MyMediaLibrary) -------------------------------------------------------------------
VCODECS = {"hevc": "H.265", "h265": "H.265", "x265": "H.265", "h264": "H.264", "x264": "H.264", "avc": "H.264",
           "avc1": "H.264", "av1": "AV1", "mpeg2video": "MPEG-2", "mpeg2": "MPEG-2", "mpeg4": "MPEG-4", "xvid": "MPEG-4",
           "divx": "MPEG-4", "msmpeg4v3": "MPEG-4", "vp9": "VP9", "vc1": "VC-1", "wmv3": "VC-1"}
ACODECS = {"eac3": "E-AC3", "ac3": "AC3", "truehd": "TrueHD", "dts": "DTS", "aac": "AAC", "flac": "FLAC", "opus": "Opus",
           "mp3": "MP3", "mp2": "MP2", "vorbis": "Vorbis", "dca": "DTS"}
LANGS = {"fr": "fra", "fre": "fra", "fra": "fra", "french": "fra", "francais": "fra", "français": "fra",
         "vff": "fra", "vfq": "fra", "vfi": "fra"}


def resolution(width, height) -> str | None:
    """4K, 1080p, 720p ou SD, d'après le grand et le petit côté (les films recadrés en scope comptent)."""
    w, h = int(width or 0), int(height or 0)
    if w <= 0 or h <= 0:
        return None
    long, short = max(w, h), min(w, h)
    if short >= 2160 or (long >= 3800 and short >= 1500):
        return "4K"
    # Films recadrés (1920 × 768) et images plus étroites (1800 × 1080, 1440 × 1080) : retour du 23 décembre 2026,
    # un 1800 × 1080 tombait en 720p.
    if (long >= 1880 and short >= 700) or (long >= 1400 and short >= 1000):
        return "1080p"
    if (long >= 1240 and short >= 520) or (long >= 900 and short >= 700):
        return "720p"
    return "SD"


def vcodec(raw) -> str | None:
    r = str(raw or "").strip().lower()
    return VCODECS.get(r) or (r.upper() if r else None)


def acodec(raw, profile="") -> str | None:
    r = str(raw or "").strip().lower()
    if not r:
        return None
    if r.startswith("pcm"):
        return "PCM"
    if r in ("dts", "dca") and re.search(r"\bma\b|master", str(profile or ""), re.I):
        return "DTS-HD MA"
    return ACODECS.get(r) or r.upper()


def is_french(code) -> bool:
    return LANGS.get(str(code or "").strip().lower()) == "fra"


def langs_simple(codes) -> str | None:
    """VF (français seul), MULTI (français et une autre), VO (sans français) ; aucune langue connue : None."""
    known = {str(c).strip().lower() for c in codes or [] if str(c or "").strip().lower() not in ("", "und", "unknown")}
    if not known:
        return None
    fr = any(is_french(c) for c in known)
    if fr and all(is_french(c) for c in known):
        return "VF"
    return "MULTI" if fr else "VO"


def hdr_of(text: str) -> str | None:
    t = text.upper()
    if re.search(r"DOLBY ?VISION|\bDOVI\b|\bDVHE\b|\bDVH1\b", t):
        return "Dolby Vision"
    if re.search(r"HDR10\+|HDR10 ?PLUS|2094-40", t):
        return "HDR10+"
    if "ARIB-STD-B67" in t or re.search(r"\bHLG\b", t):
        return "HLG"
    if re.search(r"SMPTE ?2084|\bPQ\b|HDR10", t):
        return "HDR10"
    if re.search(r"\bHDR\b|BT2020", t):
        return "HDR"
    return None


def channels(n) -> str | None:
    """Canaux audio en 7.1, 5.1, 2.0 ou 1.0 (barème du score de MyMediaLibrary) ; 7 canaux : 5.1 (6.1), 3 à 5 : 2.0."""
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return "7.1" if n >= 8 else "5.1" if n >= 6 else "2.0" if n >= 2 else "1.0"


def is_atmos(*texts) -> bool:
    return any("ATMOS" in str(t or "").upper() for t in texts)


def from_streams(streams: list[dict]) -> dict:
    """Fiche technique d'un film d'après ses flux dans le serveur multimédia (format d'Emby ; Plex est converti)."""
    video = next((s for s in streams or [] if (s.get("Type") or "").lower() == "video"), None)
    audio = [s for s in streams or [] if (s.get("Type") or "").lower() == "audio"]
    if not video and not audio:
        return {}
    main = next((a for a in audio if a.get("IsDefault")), audio[0] if audio else {})
    vtext = " ".join(str((video or {}).get(k) or "") for k in ("VideoRange", "VideoRangeType", "DisplayTitle", "Profile",
                                                                  "ExtendedVideoType", "ColorTransfer"))
    aprof = " ".join(str(main.get(k) or "") for k in ("Profile", "DisplayTitle"))
    return {"res": resolution((video or {}).get("Width"), (video or {}).get("Height")),
            "w": (video or {}).get("Width"), "h": (video or {}).get("Height"),
            "vcodec": vcodec((video or {}).get("Codec")), "acodec": acodec(main.get("Codec"), aprof),
            "ch": channels(main.get("Channels")), "atmos": is_atmos(aprof),
            "langs": sorted({str(a.get("Language")).lower() for a in audio if a.get("Language")}),
            "hdr": hdr_of(vtext)}


def from_ffprobe(payload: dict) -> dict:
    """Fiche technique d'un fichier d'après la sortie JSON de ffprobe."""
    streams = [s for s in (payload or {}).get("streams") or [] if isinstance(s, dict)]
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), {})
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    main = next((a for a in audio if (a.get("disposition") or {}).get("default")), audio[0] if audio else {})
    lang = lambda s: str((s.get("tags") or {}).get("language") or "").lower()  # noqa: E731
    text = " ".join(str(video.get(k) or "") for k in ("color_transfer", "color_primaries", "profile", "codec_name"))
    text += " " + json.dumps(video.get("side_data_list") or [])
    fmt = (payload or {}).get("format") or {}
    disp = lambda s, k: bool((s.get("disposition") or {}).get(k))  # noqa: E731
    title = lambda s: str((s.get("tags") or {}).get("title") or "")  # noqa: E731
    # Détail de l'analyse (25 décembre 2026) : les valeurs brutes à côté des valeurs retenues, et toutes les pistes.
    tracks = [{"lang": lang(a) if lang(a) not in ("", "und") else None, "codec": acodec(a.get("codec_name"), a.get("profile")),
               "ch": channels(a.get("channels")), "default": disp(a, "default"),
               "atmos": is_atmos(a.get("profile"), title(a))} for a in audio]
    subtitles = [{"lang": lang(s) if lang(s) not in ("", "und") else None,
                  "forced": disp(s, "forced") or bool(re.search(r"forc", title(s), re.I))}
                 for s in streams if s.get("codec_type") == "subtitle"]
    raw = {"w": video.get("width"), "h": video.get("height"), "vraw": video.get("codec_name"), "vprofile": video.get("profile"),
           "transfer": video.get("color_transfer"), "primaries": video.get("color_primaries"), "audio": tracks,
           "subtitles": subtitles}
    return {**{k: v for k, v in raw.items() if v not in (None, "")},
            "res": resolution(video.get("width"), video.get("height")), "vcodec": vcodec(video.get("codec_name")),
            "acodec": acodec(main.get("codec_name"), main.get("profile")), "ch": channels(main.get("channels")),
            "atmos": is_atmos(main.get("profile"), (main.get("tags") or {}).get("title")),
            "langs": sorted({lang(a) for a in audio if lang(a) not in ("", "und")}),
            "subs": sorted({lang(s) for s in streams if s.get("codec_type") == "subtitle" and lang(s) not in ("", "und")}),
            "hdr": hdr_of(text), "bitrate": int(fmt.get("bit_rate") or 0) or None,
            "duration": round(float(fmt.get("duration") or 0)) or None}


# --- ce que dit le nom du fichier (« Détail de l'analyse ») -------------------------------------------------------------
NAME_HINTS = [  # clé, motif, valeur retenue ; le premier motif trouvé pour une clé l'emporte
    ("res", r"2160p|4k|uhd", "4K"), ("res", r"1080[pi]", "1080p"), ("res", r"720p", "720p"), ("res", r"576p|480p|dvdrip", "SD"),
    ("vcodec", r"[xh]\.?265|hevc", "H.265"), ("vcodec", r"[xh]\.?264|avc", "H.264"), ("vcodec", r"av1", "AV1"),
    ("vcodec", r"xvid|divx", "MPEG-4"),
    ("hdr", r"dolby[ .]?vision|dovi|dv", "Dolby Vision"), ("hdr", r"hdr10\+|hdr10plus", "HDR10+"), ("hdr", r"hdr10", "HDR10"),
    ("hdr", r"hdr", "HDR"),
    ("version", r"multi", "MULTI"), ("version", r"vostfr|vo", "VO"), ("version", r"vff|vfq|vfi|truefrench|french|vf", "VF"),
    ("acodec", r"dts[ .-]?hd[ .-]?ma", "DTS-HD MA"), ("acodec", r"truehd", "TrueHD"), ("acodec", r"ddp|eac3|e-ac-?3|dd\+", "E-AC3"),
    ("acodec", r"ac3|dd", "AC3"), ("acodec", r"dts", "DTS"), ("acodec", r"aac", "AAC"), ("acodec", r"flac", "FLAC"),
    ("ch", r"7\.1", "7.1"), ("ch", r"5\.1", "5.1"), ("ch", r"2\.0", "2.0"),
    ("atmos", r"atmos", True),
    ("source", r"remux", "Remux"), ("source", r"blu-?ray|bdrip|brrip", "BluRay"), ("source", r"web-?dl", "WEB-DL"),
    ("source", r"webrip", "WEBRip"), ("source", r"hdtv", "HDTV"),
]


def name_hints(name: str) -> list[dict]:
    """Ce que dit le nom d'un fichier : résolution, codecs, HDR, langues, source ; le texte trouvé et la valeur lue."""
    stem = re.sub(r"\.[a-z0-9]{2,4}$", "", name or "", flags=re.I)
    out, seen = [], set()
    for key, rx, value in NAME_HINTS:
        if key in seen:
            continue
        # « DDP5.1 » : le codec audio peut être suivi des canaux, les canaux précédés du codec
        before, after = {"ch": ("(?<![0-9])", "(?![0-9])"), "acodec": ("(?<![a-z0-9])", "(?![a-z])")}.get(key, ("(?<![a-z0-9])", "(?![a-z0-9])"))
        m = re.search(rf"{before}(?:{rx}){after}", stem, re.I)
        if m:
            seen.add(key)
            out.append({"key": key, "text": m.group(0), "value": value})
    return out


def name_french(name: str) -> str:
    """Ce qui, dans le nom du fichier, annonce du français (« FRENCH », « TRUEFRENCH », « VFF », « MULTi »…) ; rien : "".
    Une piste peut être mal étiquetée, le nom peut se tromper aussi : un désaccord se signale, sans trancher."""
    return next((h["text"] for h in name_hints(os.path.basename(name or "")) if h["key"] == "version" and h["value"] in ("VF", "MULTI")), "")


def probe(path: str) -> dict:
    cmd = ["ffprobe", "-v", "error", "-show_entries",
           "format=duration,bit_rate:stream=codec_type,codec_name,profile,width,height,color_transfer,color_primaries,"
           "channels,side_data_list,disposition:stream_tags=language,title", "-of", "json", "file:" + path]  # file: : jamais une URL ni une option
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=PROBE_TIMEOUT, check=False)
    if r.returncode != 0:
        raise ValueError((r.stderr or "ffprobe").strip().splitlines()[-1][:200] if r.stderr else "ffprobe")
    return from_ffprobe(json.loads(r.stdout or "{}"))


# Codes de langue ramenés à une forme (ISO 639-1 quand il existe) : « fre », « fra », « vff » → « fr ».
LANG_CODES = {"fra": "fr", "fre": "fr", "eng": "en", "ger": "de", "deu": "de", "spa": "es", "ita": "it", "jpn": "ja",
              "kor": "ko", "chi": "zh", "zho": "zh", "por": "pt", "rus": "ru", "dut": "nl", "nld": "nl", "swe": "sv",
              "dan": "da", "nor": "no", "nob": "nb", "fin": "fi", "pol": "pl", "tur": "tr", "ara": "ar", "hin": "hi",
              "heb": "he", "cze": "cs", "ces": "cs", "gre": "el", "ell": "el", "hun": "hu", "rum": "ro", "ron": "ro",
              "tha": "th", "vie": "vi", "ukr": "uk", "ind": "id", "may": "ms", "msa": "ms", "per": "fa", "fas": "fa",
              "cat": "ca", "bul": "bg", "hrv": "hr", "srp": "sr", "slo": "sk", "slk": "sk", "slv": "sl", "ice": "is",
              "isl": "is", "tam": "ta", "tel": "te", "est": "et", "lav": "lv", "lit": "lt", "baq": "eu", "eus": "eu",
              "glg": "gl", "fil": "fil", "tgl": "tl"}


def lang_code(code) -> str | None:
    c = str(code or "").strip().lower()
    if c in ("", "und", "unknown", "mul", "zxx", "mis"):
        return None
    if is_french(c):
        return "fr"
    return LANG_CODES.get(c, c)


def lang_codes(codes) -> set[str]:
    return {x for x in (lang_code(c) for c in codes or []) if x}


def dominant(values) -> str | None:
    """Valeur la plus fréquente (les épisodes d'une série), les inconnues mises à part."""
    c = Counter(v for v in values if v)
    return c.most_common(1)[0][0] if c else None


def video_files(local: str) -> list[Path]:
    p = Path(local)
    if p.is_file():
        return [p] if p.suffix.lower() in VIDEO_EXT else []
    if not p.is_dir():
        return []
    return sorted(f for f in p.rglob("*") if f.suffix.lower() in VIDEO_EXT and f.is_file() and not f.name.startswith("."))


def _local(item: dict, cfg: dict) -> str | None:
    """Dossier (série) ou fichier (film) vu par Postero ; un film rangé seul dans son dossier : le fichier seul."""
    return paths.map_path(item.get("path") or "", cfg.get("path_map") or [])


def available() -> bool:
    return shutil.which("ffprobe") is not None


def run(cfg: dict | None = None) -> dict:
    """Relit les fichiers des films et des séries : liste, taille et date de chaque fichier vidéo, ffprobe sur les
    nouveaux ou modifiés. Le résultat de chaque titre (taille, nombre de fichiers, valeurs dominantes) est gardé."""
    cfg = cfg or config.load()
    t0 = time.time()
    items = [i for i in db.all_items() if i["type"] in ("Movie", "Series")]
    known = db.files_all()
    seen: dict[str, tuple] = {}
    todo: list[tuple[str, str, int, float]] = []
    missing, unreachable = 0, set()
    # D'abord la recherche des fichiers (longue sur un partage réseau) : sa progression se compte en titres.
    STATE.update({"running": True, "phase": "list", "done": 0, "total": len(items), "started": t0})
    for it in items:
        STATE["done"] += 1
        local = _local(it, cfg)
        if not local or not os.path.exists(local):
            missing += 1
            unreachable.add(it["id"])  # dossier absent (partage non monté ?) : ses fichiers déjà lus sont gardés
            continue
        files = video_files(local)
        for f in files:
            try:
                st = f.stat()
            except OSError:
                continue
            key = str(f)
            seen[key] = (it["id"], st.st_size, st.st_mtime)
            old = known.get(key)
            if not old or old["size"] != st.st_size or abs((old["mtime"] or 0) - st.st_mtime) > 1 or old["tech"] is None \
                    or (old["tech"] or {}).get("v", 1) < TECH_V:
                todo.append((key, it["id"], st.st_size, st.st_mtime))
    ids = {i["id"] for i in items}
    gone = [k for k, v in known.items() if k not in seen and (v["item_id"] not in ids or v["item_id"] not in unreachable)]
    if gone:
        db.files_forget(gone)
    # Fichiers inchangés : rattachés au titre actuel (un dossier peut changer de titre dans le serveur). L'ensemble des
    # fichiers à relire est fait une fois : refait pour chaque fichier, il bloquait Postero des dizaines de secondes sur
    # 27 000 fichiers tous à relire (retour du 26 décembre 2026, « Postero à la ramasse » pendant l'analyse).
    reread = {t[0] for t in todo}
    same = [(k, v[0]) for k, v in seen.items() if k not in reread]
    if same:
        db.files_touch(same)
    STATE.update({"phase": "probe", "done": 0, "total": len(todo)})
    errors: list[str] = []

    def one(job):
        key, item_id, size, mtime = job
        try:
            tech = probe(key)
        except (ValueError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
            errors.append(f"{os.path.basename(key)} : {e}"[:300])
            tech = {"error": str(e)[:200]}
        tech["v"], tech["at"] = TECH_V, round(time.time())
        STATE["done"] += 1
        return key, item_id, size, mtime, tech

    # Fiches gardées par paquets (au plus toutes les 10 s) : une écriture par fichier changeait la base sans arrêt et
    # faisait recalculer Médiathèque et Statistiques pendant toute l'analyse.
    batch, flushed = [], time.time()
    with ThreadPoolExecutor(WORKERS) as ex:
        for row in ex.map(one, todo):
            batch.append(row)
            if len(batch) >= BATCH or time.time() - flushed > BATCH_S:
                db.files_put(batch)
                batch, flushed = [], time.time()
    if batch:
        db.files_put(batch)
    state = {"at": time.time(), "duration": round(time.time() - t0, 1), "files": len(seen), "probed": len(todo),
             "errors": len(errors), "last_errors": errors[:5], "missing": missing, "titles": len(items)}
    db.meta_set("analysis", state)
    STATE["running"] = False  # finie : les caches gardés pendant l'analyse sont refaits au prochain appel
    return state


EXTRA_RE = re.compile(r"(^|[\W_])(sample|trailer|bande[\W_]?annonce|featurette|extras?|bonus)([\W_]|$)", re.I)


def _folder_of(item: dict, cfg: dict) -> str | None:
    """Ce que « Relire » parcourt : le dossier d'une série ; pour un film, son dossier (le fichier a pu être remplacé,
    sous un autre nom), sauf si ce dossier en contient d'autres (médiathèque « à plat ») : alors le fichier seul."""
    local = _local(item, cfg)
    if not local or item["type"] != "Movie" or os.path.isdir(local) or Path(local).suffix.lower() not in VIDEO_EXT:
        return local
    folder = Path(local).parent
    if not folder.is_dir():
        return local
    others = (_local(o, cfg) or "" for o in db.all_items() if o["type"] in ("Movie", "Series") and o["id"] != item["id"])
    if any(o and (Path(o) == folder or folder in Path(o).parents) for o in others):
        return local
    return str(folder)


def _main_files(folder: Path) -> list[Path]:
    """Fichiers vidéo d'un dossier de film, sans les bonus (extrait, bande-annonce, dossier Extras…)."""
    return [f for f in video_files(str(folder))
            if not any(EXTRA_RE.search(part) for part in f.relative_to(folder).parts)]


def run_one(item: dict, cfg: dict | None = None) -> dict:
    """Relit le dossier d'un seul titre (bouton « Relire » de la fiche) : ffprobe sur chaque fichier, même inchangé ; un
    fichier remplacé (autre nom) est lu et compte pour le score, l'ancien est oublié. Refusé pendant l'analyse de toute
    la médiathèque."""
    cfg = cfg or config.load()
    if not available():
        raise UserError(tr("ffprobe introuvable : il est livré dans l'image Docker de Postero"))
    local = _folder_of(item, cfg)
    if not local or not os.path.exists(local):
        raise UserError(tr("Dossier introuvable : {path}", path=local or item.get("path") or "?"))
    if not LOCK.acquire(blocking=False):
        raise UserError(tr("Analyse des fichiers en cours : réessayez quand elle sera finie"))
    try:
        t0 = time.time()
        files, errors = (_main_files(Path(local)) if os.path.isdir(local) and item["type"] == "Movie" else video_files(local)), []
        for f in files:
            try:
                st = f.stat()
                tech = probe(str(f))
            except (ValueError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
                errors.append(f"{f.name} : {e}"[:300])
                tech, st = {"error": str(e)[:200]}, None
            tech["v"], tech["at"] = TECH_V, round(time.time())
            db.file_put(str(f), item["id"], st.st_size if st else 0, st.st_mtime if st else 0, tech)
        keep = {str(f) for f in files}
        db.files_forget([r["path"] for r in db.files_of_folder(item["type"], item.get("path") or "", item["id"])
                         if r["item_id"] == item["id"] and r["path"] not in keep])
        return {"files": len(files), "errors": len(errors), "last_errors": errors[:5], "duration": round(time.time() - t0, 1)}
    finally:
        LOCK.release()


def start(force: bool = False) -> bool:
    """Analyse en tâche de fond (après un scan, ou le bouton des Réglages) ; une seule à la fois."""
    cfg = config.load()
    if not (cfg.get("analysis_enabled") or force) or LOCK.locked():
        return False
    if not available():
        db.meta_set("analysis", {"at": time.time(), "error": tr("ffprobe introuvable : il est livré dans l'image Docker de Postero")})
        return False

    def work():
        with LOCK:
            try:
                st = run(cfg)
                if st and (st.get("probed") or st.get("errors") or force):  # une analyse sans rien de neuf ne se note pas
                    from . import journal
                    journal.safe("scan", "analysis", {k: st.get(k) for k in ("files", "probed", "errors", "duration", "titles")})
                from . import stats  # import tardif : stats importe ce module

                stats.snapshot()
            except Exception as e:  # une analyse ratée ne doit rien casser : notée pour les Réglages
                log.exception("Analyse des fichiers")
                db.meta_set("analysis", {"at": time.time(), "error": str(e) or type(e).__name__})
            finally:
                STATE["running"] = False

    ctx = contextvars.copy_context()  # le journal garde qui a lancé l'analyse
    threading.Thread(target=ctx.run, args=(work,), name="analysis", daemon=True).start()
    return True


def status() -> dict:
    return {**(db.meta_get("analysis") or {}), "running": LOCK.locked(), "progress": {k: STATE.get(k) for k in ("phase", "done", "total")},
            "available": available(), "files": db.files_count()}
