"""Réglages › Genres (maquette 3 validée le 23 décembre 2026, accord de Guillaume pour écrire dans Emby) : genres de
la médiathèque avec leur nombre de titres, doublons probables (même genre en anglais et en français, ou écrit
autrement), fusion d'un genre dans un autre.

La fusion lit la fiche complète de chaque titre, remplace le genre, ajoute « Genres » aux champs verrouillés (une
actualisation des métadonnées ne le remet pas) et l'enregistre par l'API du serveur. Les genres et les verrous de
chaque titre sont gardés au Journal avant l'écriture (sauvegarde) : « Annuler » les remet tels quels. Plex : non."""
import threading
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import config, db, deps, journal
from .catalog import _by_id, _display
from .errors import UserError
from .i18n import tr

# Genres de TMDB (source des métadonnées d'Emby et de Jellyfin) : nom anglais → nom français
EN_FR = {
    "Adventure": "Aventure", "Comedy": "Comédie", "Documentary": "Documentaire", "Drama": "Drame", "Family": "Familial",
    "Fantasy": "Fantastique", "History": "Histoire", "Horror": "Horreur", "Music": "Musique", "Mystery": "Mystère",
    "Science Fiction": "Science-Fiction", "War": "Guerre", "TV Movie": "Téléfilm", "Action & Adventure": "Action & Aventure",
    "Kids": "Enfants", "News": "Actualités", "Reality": "Réalité", "Sci-Fi & Fantasy": "Science-Fiction & Fantastique",
    "Soap": "Feuilleton", "War & Politics": "Guerre & Politique", "Biography": "Biographie", "Sport": "Sport",
    "Musical": "Comédie musicale", "Suspense": "Suspense", "Children": "Enfants", "Mini-Series": "Mini-série",
}
FR = set(EN_FR.values())
WORKERS = 6
# Avancement de la fusion en cours (retour du 23/12 : « aucune idée de l'avancement ») : lu par /api/genres/progress
# pendant que la fusion tourne ; titres traités sur le total.
PROGRESS: dict = {"running": False, "src": "", "dst": "", "done": 0, "total": 0}
_PLOCK = threading.Lock()


def _norm(g: str) -> str:
    s = unicodedata.normalize("NFKD", g).encode("ascii", "ignore").decode().casefold()
    return "".join(ch for ch in s if ch.isalnum())


def _titles(by_id: dict) -> list[dict]:
    return [it for it in by_id.values() if it["type"] in ("Movie", "Series")]


def _split(it: dict) -> list[str]:
    return [g for g in (it.get("genres") or "").split("|") if g]


def _ignored() -> set[str]:
    return set(db.meta_get("genres_ignored") or [])


def listing() -> dict:
    by_id = _by_id()
    titles = _titles(by_id)
    counts = Counter(g for it in titles for g in set(_split(it)))
    pairs, seen = [], set()
    for g in sorted(counts, key=lambda x: -counts[x]):  # anglais → français
        dst = EN_FR.get(g)
        if dst and dst in counts and dst != g:
            pairs.append((g, dst))
            seen.add(g)
    groups: dict[str, list[str]] = {}
    for g in counts:  # même genre écrit autrement (casse, tiret, accent) : le moins courant dans le plus courant
        groups.setdefault(_norm(g), []).append(g)
    for names in groups.values():
        if len(names) < 2:
            continue
        # le nom français d'abord (même sens que les paires anglais → français), puis le plus courant, avec majuscule
        dst = max(names, key=lambda x: (x in FR, counts[x], x[:1].isupper(), x))
        pairs += [(n, dst) for n in names if n != dst and n not in seen and n not in FR]
    ign = _ignored()
    pairs = [(s, d) for s, d in pairs if f"{s}\t{d}" not in ign]
    dup = {s for s, _ in pairs}
    return {"titles": len(titles),
            "genres": [{"name": g, "count": counts[g], "dup": g in dup} for g in sorted(counts, key=str.casefold)],
            "pairs": [{"src": s, "src_n": counts[s], "dst": d, "dst_n": counts[d]} for s, d in pairs]}


def ignore(src: str, dst: str) -> dict:
    ign = _ignored() | {f"{src}\t{dst}"}
    db.meta_set("genres_ignored", sorted(ign))
    journal.log("genres", "ignore", {"src": src, "dst": dst})
    return {"ok": True}


def _items(dto: dict, names: list[str]) -> list[dict]:
    ids = {g.get("Name"): g.get("Id") for g in dto.get("GenreItems") or [] if isinstance(g, dict)}
    return [{"Name": n, **({"Id": ids[n]} if ids.get(n) else {})} for n in names]


def _write(srv, rid: str, dto: dict, genres: list[str], locked: list[str]) -> None:
    dto = {**dto, "Genres": genres, "GenreItems": _items(dto, genres), "LockedFields": locked}
    srv.update_item(rid, dto)


def merge(src: str, dst: str) -> dict:
    """Remplace src par dst sur tous les titres qui ont src, et verrouille les genres de ces titres."""
    src, dst = src.strip(), dst.strip()
    if not src or not dst or src == dst:
        raise UserError(tr("Choisissez deux genres différents"))
    cfg = config.load()
    by_id = _by_id(skipped=True)
    todo = [it for it in _titles(by_id) if src in _split(it)]
    if not todo:
        raise UserError(tr("Aucun titre n'a ce genre"))
    primary = deps.make_emby(cfg)
    backup: dict[str, dict] = {}
    failed: list[list[str]] = []

    def one(it: dict):
        try:
            return _one(it)
        finally:
            with _PLOCK:
                PROGRESS["done"] += 1

    def _one(it: dict):
        try:
            srv, rid = deps.server_for(it["id"], cfg, primary)
            dto = srv.item_full(rid)
            before = [g for g in dto.get("Genres") or [] if isinstance(g, str)]
            locked = [f for f in dto.get("LockedFields") or [] if isinstance(f, str)]
            after = list(dict.fromkeys(dst if g == src else g for g in before))
            if src not in before:  # déjà changé dans Emby : la base locale suit
                return it["id"], before, None, None
            _write(srv, rid, dto, after, locked if "Genres" in locked else [*locked, "Genres"])
            return it["id"], after, {"genres": before, "locked": locked}, None
        except UserError:
            raise
        except Exception as e:  # noqa: BLE001 - un titre en échec n'arrête pas les autres
            return it["id"], None, None, str(e) or type(e).__name__

    with _PLOCK:
        PROGRESS.update(running=True, src=src, dst=dst, done=0, total=len(todo))
    try:
        with ThreadPoolExecutor(WORKERS) as ex:
            results = list(ex.map(one, todo))
    finally:
        with _PLOCK:
            PROGRESS["running"] = False
    for iid, genres, saved, err in results:
        if err:
            failed.append([_display(by_id[iid])[:120], err[:200]])
            continue
        db.set_genres(iid, genres)
        if saved:
            backup[iid] = saved
    if backup or failed:
        journal.log("genres", "merge", {"src": src, "dst": dst, "count": len(backup), "failed": failed[:50]},
                    undo={"op": "genres", "items": backup} if backup else None)
    return {"ok": not failed, "changed": len(backup), "failed": failed}


def progress() -> dict:
    with _PLOCK:
        return dict(PROGRESS)


def restore(items: dict[str, dict]) -> None:
    """« Annuler » d'une fusion : chaque titre reprend ses genres et ses verrous d'avant."""
    cfg = config.load()
    primary = deps.make_emby(cfg)

    def one(pair):
        iid, b = pair
        srv, rid = deps.server_for(iid, cfg, primary)
        _write(srv, rid, srv.item_full(rid), b["genres"], b["locked"])
        db.set_genres(iid, b["genres"])

    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, items.items()))
