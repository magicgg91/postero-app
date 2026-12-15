"""Correspondance de chemins Emby -> disque local, et choix du nom de fichier attendu par Emby."""
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path

from .errors import UserError
from .i18n import tr

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts", ".m2ts", ".mpg", ".mpeg", ".iso", ".webm"}
IMG_EXT = (".jpg", ".jpeg", ".png", ".gif", ".tbn")


def _posix(p: str) -> str:
    return p.replace("\\", "/")


def map_path(emby_path: str, path_map: list[dict]) -> str | None:
    """Remplace le préfixe Emby par le préfixe local (le plus long préfixe gagne).

    Sans règle correspondante, le chemin est renvoyé tel quel (cas où l'outil monte les dossiers aux mêmes
    endroits qu'Emby)."""
    if not emby_path:
        return None
    p = _posix(emby_path)
    best = None
    for row in path_map or []:
        pre = _posix(row["emby"]).rstrip("/")
        if (p == pre or p.startswith(pre + "/")) and (best is None or len(pre) > len(best[0])):
            best = (pre, row["local"].rstrip("/"))
    if best:
        return best[1] + p[len(best[0]):]
    return p


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _is_shared_movie_dir(directory: Path, stem: str) -> bool:
    """Dossier contenant plusieurs films ? (alors seuls les noms basés sur le fichier vidéo sont lus par Emby)"""
    base = stem.split(" - ")[0]
    if directory.is_dir():
        bases = {Path(f).stem.split(" - ")[0] for f in os.listdir(directory) if Path(f).suffix.lower() in VIDEO_EXT}
        bases.add(base)
        return len(bases) > 1
    return _norm(directory.name) != _norm(base)


def target_for(item: dict, items_by_id: dict, path_map: list[dict], movie_naming: str = "auto", server: str = "emby") -> dict:
    """Retourne {dir, base, names_to_clear, reason} ou lève ValueError si le chemin est inutilisable.

    server : « plex » suit les noms lus par Plex (ressources locales) : film d'un dossier partagé au nom exact du
    fichier vidéo, saison en SeasonNN dans son dossier (seasonNN dans celui de la série s'il n'y en a pas)."""
    plex = server == "plex"
    t = item["type"]
    if t == "Movie":
        local = map_path(item["path"], path_map)
        if not local:
            raise UserError(tr("Le serveur ne donne aucun chemin pour ce film"))
        f = Path(local)
        directory, stem = f.parent, f.stem
        shared = {"poster": False, "name": True}.get(movie_naming)
        if shared is None:
            shared = _is_shared_movie_dir(directory, stem)
        if shared and plex:
            base = stem
            names = [stem, f"{stem}-poster", f"{stem}-cover", f"{stem}-default", f"{stem}-movie"]
            reason = tr("dossier partagé : nom du fichier vidéo")
        elif shared:
            base = f"{stem}-poster"
            names = [stem, f"{stem}-poster", f"{stem}-cover", f"{stem}-default", f"{stem}-movie"]
            reason = tr("dossier partagé : nom du fichier vidéo + -poster")
        else:
            base = "poster"
            names = [stem, f"{stem}-poster", f"{stem}-cover", f"{stem}-default", f"{stem}-movie",
                     "folder", "poster", "cover", "default", "movie"]
            reason = tr("dossier dédié au film : poster")
    elif t == "Series":
        local = map_path(item["path"], path_map)
        if not local:
            raise UserError(tr("Le serveur ne donne aucun chemin pour cette série"))
        directory = Path(local)
        base = "poster"
        names = ["folder", "poster", "cover", "default", "show"]
        reason = tr("dossier de la série : poster")
    elif t == "Season":
        series = items_by_id.get(item.get("parent_id") or "")
        src = (series or item)["path"]
        local = map_path(src, path_map)
        if not local:
            raise UserError(tr("Le serveur ne donne aucun chemin pour cette saison"))
        directory = Path(local)
        if not series:  # pas de série connue : on remonte d'un niveau depuis le dossier de saison
            directory = directory.parent
        n = item.get("idx")
        if n is None:
            raise UserError(tr("Numéro de saison inconnu"))
        if plex:
            own = map_path(item.get("path") or "", path_map) if series else None
            if n == 0:
                base, names = "season-specials-poster", ["season-specials-poster"]
                reason = tr("dossier de la série : season-specials-poster")
            elif own and Path(own) != directory:
                directory = Path(own)
                base = f"Season{n:02d}"
                names = [base, f"season{n:02d}-poster", "poster"]
                reason = tr("dossier de la saison : SeasonNN")
            else:
                base = f"season{n:02d}"
                names = [base, f"season{n:02d}-poster"]
                reason = tr("dossier de la série : seasonNN")
            return {"dir": directory, "base": base, "names": names, "reason": reason}
        base = "season-specials-poster" if n == 0 else f"season{n:02d}-poster"
        names = [base]
        reason = tr("dossier de la série : seasonNN-poster")
    else:
        raise UserError(tr("Type non pris en charge : {type}", type=t))
    return {"dir": directory, "base": base, "names": names, "reason": reason}


def existing_conflicts(target: dict) -> list[Path]:
    """Images déjà présentes qu'Emby pourrait lire avant (ou à la place de) notre fichier."""
    d: Path = target["dir"]
    if not d.is_dir():
        return []
    wanted = {n.lower() for n in target["names"]}
    out = []
    for f in sorted(d.iterdir()):
        if f.is_file() and f.suffix.lower() in IMG_EXT and f.stem.lower() in wanted:
            out.append(f)
    return out


def backup_path(backup_dir: Path, name: str) -> Path:
    """Nom de sauvegarde daté et unique : deux écritures dans la même seconde ne s'écrasent pas."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    p, n = backup_dir / f"{stamp}-{name}", 1
    while p.exists():
        n += 1
        p = backup_dir / f"{stamp}-{n}-{name}"
    return p


def write_poster(target: dict, data: bytes, ext: str, backup_dir: Path) -> dict:
    """Sauvegarde les images concurrentes, puis écrit le nouveau fichier. Retourne ce qu'il faut pour annuler."""
    d: Path = target["dir"]
    if not d.is_dir():
        raise UserError(tr("Dossier introuvable pour l'outil : {dir} "
                           "(vérifier les volumes et la correspondance de chemins)", dir=d))
    final = d / f"{target['base']}{ext}"
    backups = []
    for f in existing_conflicts(target):
        b = backup_path(backup_dir, f.name)
        shutil.copy2(f, b)
        backups.append({"path": str(f), "backup": str(b)})
        if f != final:
            f.unlink()
    tmp = d / f".{final.name}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, final)
    return {"written": str(final), "backups": backups}


def undo_write(info: dict) -> None:
    w = info.get("written")
    if w and Path(w).exists():
        Path(w).unlink()
    for b in info.get("backups", []):
        if Path(b["backup"]).exists():  # absente si un nettoyage des sauvegardes l'a retirée
            dest = Path(b["path"])
            tmp = dest.with_name(f".{dest.name}.tmp")
            shutil.copy2(b["backup"], tmp)  # copie complète d'abord : une coupure ne laisse pas d'image tronquée
            os.replace(tmp, dest)
