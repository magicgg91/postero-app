"""« Quoi de neuf » et « À propos » : journal des nouveautés livré avec l'application, version installée,
vérification d'une nouvelle version sur GitHub.

- Le journal est `app/changelog.json`, écrit à la main à chaque PR, la plus récente entrée en tête.
  `VERSION` est le numéro de cette entrée : une PR qui oublie le journal fait échouer les tests.
- Le fichier est contrôlé strictement par `clean` ; un fichier abîmé arrête le démarrage (erreur de développement).
- Ce qui a été vu (page Quoi de neuf) et fermé (bandeau) est gardé en base : valable pour tous les appareils.
- La vérification d'une nouvelle version est faite par le serveur, jamais par le navigateur : API publique de GitHub,
  sans jeton, une demande par heure au plus. `POSTERO_UPDATE_CHECK=off` la coupe. Rien ne se met à jour tout seul.
"""
import datetime
import json
import os
import re
import threading
import time
from pathlib import Path

import httpx

from . import db, tls
from .gitversion import SHA as _SHA, git_commit
from .errors import UserError

VERSION = 165  # numéro de l'entrée la plus récente de changelog.json (le numéro de la PR qui l'apporte)
FILE = Path(__file__).with_name("changelog.json")
REPO = "magicgg91/postero-app"
DEVELOPER = "magicgg91"
KINDS = ("new", "better", "fix")
MAX_ENTRIES, MAX_ITEMS, MAX_TEXT = 500, 20, 300
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


# --- journal ------------------------------------------------------------------
def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _text(v) -> str:
    if not isinstance(v, str) or not v.strip() or len(v) > MAX_TEXT or "<" in v or _CTRL.search(v):
        raise UserError("texte invalide")
    return v.strip()


def clean(data) -> list[dict]:
    """Recopie le journal champ par champ (les champs inconnus sont écartés) ; ValueError à la moindre erreur."""
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise UserError("journal : liste « entries » attendue")
    entries = data["entries"]
    if not 1 <= len(entries) <= MAX_ENTRIES:
        raise UserError(f"journal : 1 à {MAX_ENTRIES} entrées")
    out, prev = [], None
    for e in entries:
        if not isinstance(e, dict) or not _int(e.get("version")) or e["version"] < 1:
            raise UserError("journal : numéro de version entier attendu")
        v = e["version"]
        if prev is not None and v >= prev:
            raise UserError(f"journal : les numéros doivent décroître ({prev} puis {v})")
        d = e.get("date")
        if not isinstance(d, str) or not _DATE.fullmatch(d):
            raise UserError(f"journal {v} : date AAAA-MM-JJ attendue")
        try:
            datetime.date.fromisoformat(d)
        except ValueError:
            raise UserError(f"journal {v} : date impossible") from None
        items = e.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
            raise UserError(f"journal {v} : 1 à {MAX_ITEMS} lignes")
        rows = []
        for it in items:
            if not isinstance(it, dict) or it.get("kind") not in KINDS:
                raise UserError(f"journal {v} : genre new, better ou fix attendu")
            try:
                row = {"kind": it["kind"], "text": _text(it.get("text"))}
                if "en" in it:  # traduction anglaise, facultative
                    row["en"] = _text(it["en"])
                rows.append(row)
            except ValueError:
                raise UserError(f"journal {v} : texte vide, trop long ou avec « < »") from None
        out.append({"version": v, "date": d, "items": rows})
        prev = v
    return out


def localized(entries: list[dict], lang: str) -> list[dict]:
    """Copies du journal dans la langue demandée : en anglais, « text » prend la traduction « en » quand elle existe.
    La clé « en » n'est jamais rendue."""
    out = []
    for e in entries:
        items = []
        for it in e["items"]:
            row = {k: v for k, v in it.items() if k != "en"}
            if lang == "en" and it.get("en"):
                row["text"] = it["en"]
            items.append(row)
        out.append({**e, "items": items})
    return out


def load(path: Path = FILE) -> list[dict]:
    return clean(json.loads(path.read_text("utf-8")))


ENTRIES = load()  # au chargement du module : un journal abîmé empêche le démarrage


def latest() -> int:
    return ENTRIES[0]["version"]


# --- vu / fermé ---------------------------------------------------------------
def init_news(existing_install: bool) -> None:
    """Première fois : une installation neuve part de la version actuelle (pas de bandeau à l'arrivée) ;
    une installation d'avant cette fonction part de 0 (le bandeau annonce la mise à jour)."""
    if db.meta_get("news_seen") is None:
        start = 0 if existing_install else latest()
        db.meta_set("news_seen", start)
        db.meta_set("news_dismissed", start)


def news_state() -> dict:
    return {"latest": latest(), "date": ENTRIES[0]["date"],
            "seen": int(db.meta_get("news_seen", 0) or 0), "dismissed": int(db.meta_get("news_dismissed", 0) or 0)}


def mark(seen=None, dismissed=None) -> dict:
    """Les numéros ne font que monter, et jamais au-delà de la version installée."""
    for key, v in (("news_seen", seen), ("news_dismissed", dismissed)):
        if v is None:
            continue
        if not _int(v) or v < 0:
            raise UserError("numéro entier positif attendu")
        db.meta_set(key, max(int(db.meta_get(key, 0) or 0), min(v, latest())))
    return news_state()


# --- version installée --------------------------------------------------------
COMMIT_FILE = Path(__file__).resolve().parent.parent / "COMMIT"  # écrit au build de l'image (Dockerfile)


def installed_commit() -> str | None:
    env = (os.environ.get("POSTERO_COMMIT") or "").strip().lower()
    if _SHA.fullmatch(env):
        return env
    try:
        sha = COMMIT_FILE.read_text().strip().lower()
        if _SHA.fullmatch(sha):
            return sha
    except OSError:
        pass
    return git_commit(COMMIT_FILE.parent / ".git")  # lancé depuis un clone du dépôt, hors Docker


# --- nouvelle version sur GitHub ----------------------------------------------
API = "https://api.github.com"
TIMEOUT = 5.0
MAX_BYTES = 256 * 1024
TTL = 3600       # résultat gardé une heure : une demande par heure au plus
FORCE_MIN = 60   # « Vérifier maintenant » : une fois par minute au plus
MAX_UPCOMING = 10
TRANSPORT = None  # les tests y mettent un faux GitHub
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "result": None}


def check_disabled() -> bool:
    return (os.environ.get("POSTERO_UPDATE_CHECK") or "").strip().lower() in ("off", "0", "false", "no", "non")


def _get(client: httpx.Client, path: str, accept: str) -> bytes:
    """GET sur api.github.com seulement, sans redirection, réponse de 256 ko au plus."""
    with client.stream("GET", API + path, headers={"Accept": accept, "User-Agent": "Postero",
                                                   "X-GitHub-Api-Version": "2022-11-28"}) as r:
        if r.status_code != 200:
            raise UserError(f"GitHub a répondu {r.status_code}")
        body = b""
        for chunk in r.iter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                raise UserError("réponse trop grande")
    return body


def _upcoming(client: httpx.Client, sha: str) -> list[dict]:
    """Entrées du journal de la nouvelle version absentes de celle installée ; rien si ce journal est illisible."""
    try:
        raw = _get(client, f"/repos/{REPO}/contents/app/changelog.json?ref={sha}", "application/vnd.github.raw+json")
        entries = clean(json.loads(raw))
    except (ValueError, httpx.HTTPError):
        return []
    return [e for e in entries if e["version"] > VERSION][:MAX_UPCOMING]


def _check(commit: str) -> dict:
    now = time.time()
    try:
        with httpx.Client(verify=tls.CONTEXT, timeout=TIMEOUT, follow_redirects=False, transport=TRANSPORT) as client:
            data = json.loads(_get(client, f"/repos/{REPO}/branches/main", "application/vnd.github+json"))
            sha = str((data.get("commit") or {}).get("sha") or "").lower()
            if not _SHA.fullmatch(sha):
                raise UserError("réponse inattendue")
            up = sha == commit
            return {"state": "ok", "upToDate": up, "latest": sha, "checkedAt": now,
                    "upcoming": [] if up else _upcoming(client, sha)}
    except (ValueError, AttributeError, httpx.HTTPError):
        return {"state": "indisponible", "checkedAt": now}


def update_check(force: bool = False) -> dict:
    if check_disabled():
        return {"state": "desactive"}
    commit = installed_commit()
    if not commit:
        return {"state": "developpement"}
    with _lock:
        age = time.time() - _cache["at"]
        cached = _cache["result"]
        if cached is None or age >= TTL or (force and age >= FORCE_MIN):
            cached = _check(commit)
            _cache.update(at=time.time(), result=cached)
    return cached


def reset_cache() -> None:
    _cache.update(at=0.0, result=None)
