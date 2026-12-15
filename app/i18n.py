"""Langue de l'interface : français ou anglais (Réglages › Compte, choix du 15 décembre 2026).

- Réglage « auto » par défaut : la langue du navigateur (en-tête Accept-Language) ; le français s'il préfère le
  français, l'anglais sinon. Sans en-tête (scripts, tests) : le français.
- Le français est la langue d'écriture : chaque texte français sert de clé dans `locales/en.json`.
  Un texte sans traduction reste en français (les tests vérifient qu'il n'en manque aucun).
- Trois parties dans ce fichier :
  - `html` : textes des pages (index.html, login.html, offline.html), remplacés par le serveur à l'envoi de la
    page ; une clé qui contient « < » remplace ce bout de HTML tel quel (pour changer l'ordre des mots) ;
  - `js` : textes de app.js et login.js, envoyés avec la page (balise <script type="application/json">) ;
  - `server` : messages du serveur (erreurs, tâches de fond, notifications, outil de réinitialisation).
- Langue d'une requête : posée par un middleware dans `_current` (contextvars, suivie dans les threads des
  routes). Hors requête (tâches de fond, notifications, scan automatique) : le réglage, et en « auto » la langue du
  dernier navigateur venu (`lang_seen`).
"""
import json
import re
from contextvars import ContextVar
from pathlib import Path

from . import db

LANGS = ("fr", "en")
CHOICES = ("auto",) + LANGS
FILE = Path(__file__).parent / "locales" / "en.json"
_current: ContextVar[str | None] = ContextVar("postero_lang", default=None)


def _load() -> dict:
    data = json.loads(FILE.read_text("utf-8"))
    return {k: dict(data.get(k) or {}) for k in ("html", "js", "server")}


EN = _load()


# --- langue -------------------------------------------------------------------
def setting() -> str:
    v = db.meta_get("lang", "auto")
    return v if v in CHOICES else "auto"


def set_setting(value) -> str:
    from .errors import UserError
    if value not in CHOICES:
        raise UserError(tr("Langue inconnue"))
    db.meta_set("lang", value)
    return value


def from_header(header: str | None) -> str:
    """Première langue connue (français ou anglais) dans l'ordre de préférence du navigateur ; une autre langue
    seulement (allemand…) : l'anglais ; pas d'en-tête : le français."""
    if not header or not header.strip():
        return "fr"
    prefs = []
    for i, part in enumerate(header.split(",")[:20]):
        tag, _, params = part.strip().partition(";")
        q = 1.0
        m = re.search(r"q=([0-9.]+)", params)
        if m:
            try:
                q = float(m.group(1))
            except ValueError:
                q = 0.0
        if q > 0:
            prefs.append((-q, i, tag.strip().lower().split("-")[0]))
    for _, _, code in sorted(prefs):
        if code in LANGS:
            return code
        if code == "*":
            return "fr"
    return "en" if prefs else "fr"


def for_header(header: str | None) -> str:
    s = setting()
    return s if s != "auto" else from_header(header)


def remember(lang: str) -> None:
    """Langue du dernier navigateur venu, pour ce qui part sans requête (notifications, tâches de fond)."""
    if lang in LANGS and db.meta_get("lang_seen") != lang:
        db.meta_set("lang_seen", lang)


def background() -> str:
    s = setting()
    if s != "auto":
        return s
    v = db.meta_get("lang_seen")
    return v if v in LANGS else "fr"


def current() -> str:
    return _current.get() or background()


def use(lang: str | None):
    """Pose la langue de la requête en cours ; rend le jeton pour revenir à la précédente."""
    return _current.set(lang if lang in LANGS else None)


def reset(token) -> None:
    _current.reset(token)


# --- messages du serveur ------------------------------------------------------
def tr(msg: str, /, lang: str | None = None, **kw) -> str:
    """Message dans la langue de la requête (ou celle donnée) ; `kw` remplit les « {nom} » du texte."""
    lang = lang or current()
    s = EN["server"].get(msg, msg) if lang == "en" else msg
    return s.format(**kw) if kw else s


# --- pages ----------------------------------------------------------------------
_COMMENT = re.compile(r"<!--.*?-->[ \t]*\n?", re.S)
_TAG = re.compile(r"<(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")
_ATTR = re.compile(r'(\s(?:title|aria-label|placeholder|alt|data-tip|data-seg|data-srv|content)=")([^"]*)(")')
TEXT_ATTRS = ("title", "aria-label", "placeholder", "alt", "data-tip", "data-seg", "data-srv")


def _key(text: str) -> str:
    return " ".join(text.split())


def page_parts(html: str):
    """Textes d'une page, sans ses commentaires : ("text", texte) pour un texte entre deux balises,
    ("attr", valeur) pour un attribut de texte. Sert à la traduction et aux tests."""
    html = _COMMENT.sub("", html)
    pos = 0
    for m in _TAG.finditer(html):
        if m.start() > pos:
            yield "text", html[pos:m.start()]
        for a in _ATTR.finditer(m.group(0)):
            if not a.group(1).strip().startswith("content"):
                yield "attr", a.group(2)
        pos = m.end()
    if pos < len(html):
        yield "text", html[pos:]


def translate_page(html: str, lang: str) -> str:
    html = _COMMENT.sub("", html)
    if lang != "en":
        return html
    d = EN["html"]
    for k in sorted((k for k in d if "<" in k), key=len, reverse=True):
        html = html.replace(k, d[k])
    html = html.replace('<html lang="fr">', '<html lang="en">', 1)

    def text(raw: str) -> str:
        k = _key(raw)
        if not k or k not in d:
            return raw
        lead = raw[:len(raw) - len(raw.lstrip())]
        trail = raw[len(raw.rstrip()):]
        return lead + d[k] + trail

    def tag(t: str) -> str:
        if t.startswith(("<meta", "<link")):
            return t
        return _ATTR.sub(lambda a: a.group(1) + (d.get(_key(a.group(2)), a.group(2))
                                                 if not a.group(1).strip().startswith("content") else a.group(2))
                         + a.group(3), t)

    out, pos = [], 0
    for m in _TAG.finditer(html):
        out.append(text(html[pos:m.start()]))
        out.append(tag(m.group(0)))
        pos = m.end()
    out.append(text(html[pos:]))
    return "".join(out)


def js_block(lang: str) -> str:
    """Textes de l'interface pour app.js et login.js : rien en français (le texte est déjà la clé)."""
    if lang != "en":
        return ""
    data = json.dumps(EN["js"], ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f'<script id="i18n" type="application/json">{data}</script>\n'
