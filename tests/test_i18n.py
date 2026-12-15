"""Langue de l'interface (français / anglais) : choix de la langue, traductions complètes, pages et messages."""
import ast
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import changelog, db, i18n, main

APP = Path(__file__).resolve().parent.parent / "app"
STATIC = APP / "static"
DATA = json.loads(i18n.FILE.read_text("utf-8"))


@pytest.fixture()
def client():
    with TestClient(main.app) as c:
        yield c
    db.meta_set("lang", "auto")
    db.meta_set("lang_seen", "")


@pytest.mark.parametrize("header,lang", [
    (None, "fr"), ("", "fr"), ("fr-FR,fr;q=0.9,en;q=0.8", "fr"), ("en-US,en;q=0.9", "en"),
    ("de-DE,de;q=0.9", "en"), ("de-DE,fr;q=0.5", "fr"), ("en;q=0.2,fr;q=0.8", "fr"), ("*", "fr"),
    ("fr;q=0,en", "en"), ("es,en-GB;q=0.7,fr;q=0.6", "en"),
])
def test_langue_du_navigateur(header, lang):
    assert i18n.from_header(header) == lang


def test_message_du_serveur_traduit():
    assert i18n.tr("Langue inconnue", lang="en") == "Unknown language"
    assert i18n.tr("Langue inconnue", lang="fr") == "Langue inconnue"
    assert i18n.tr("Texte sans traduction", lang="en") == "Texte sans traduction"


# --- tout est traduit ----------------------------------------------------------------
_ESC = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def _read_string(src: str, i: int):
    """Littéral "…" ou '…' qui commence en i : (valeur, fin)."""
    q, out, i = src[i], [], i + 1
    while src[i] != q:
        if src[i] == "\\":
            i, c = _escape(src, i + 1)
            out.append(c)
        else:
            out.append(src[i])
            i += 1
    return "".join(out), i + 1


def _escape(src: str, i: int):
    c = src[i]
    if c == "u":
        if src[i + 1] == "{":
            j = src.index("}", i)
            return j + 1, chr(int(src[i + 2:j], 16))
        return i + 5, chr(int(src[i + 1:i + 5], 16))
    if c == "x":
        return i + 3, chr(int(src[i + 1:i + 3], 16))
    if c == "\n":
        return i + 1, ""
    return i + 1, _ESC.get(c, c)


def _skip_expr(src: str, i: int, stop: str):
    """Avance jusqu'au premier caractère de `stop` hors parenthèses, crochets, accolades, textes."""
    depth = 0
    while True:
        c = src[i]
        if depth == 0 and c in stop:
            return i
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c in "\"'":
            i = _read_string(src, i)[1]
            continue
        elif c == "`":
            i = _read_template(src, i)[1]
            continue
        i += 1


def _read_template(src: str, i: int):
    """Gabarit `…${…}…` qui commence en i : (morceaux de texte, fin)."""
    parts, cur, i = [], [], i + 1
    while src[i] != "`":
        if src[i] == "\\":
            i, c = _escape(src, i + 1)
            cur.append(c)
        elif src.startswith("${", i):
            parts.append("".join(cur))
            cur = []
            i = _skip_expr(src, i + 2, "}") + 1
        else:
            cur.append(src[i])
            i += 1
    parts.append("".join(cur))
    return parts, i + 1


def _literal(src: str, i: int):
    """Texte littéral en i (après les blancs), ou None si l'argument est calculé."""
    while src[i].isspace():
        i += 1
    if src[i] in "\"'":
        return _read_string(src, i)[0]
    if src[i] == "`":
        parts, _ = _read_template(src, i)
        return parts[0] if len(parts) == 1 else None
    return None


def js_keys(src: str) -> set:
    """Clés de traduction d'un script : L("…"), L`…`, nt(n, "…", "…"), plural(n, "mot")."""
    keys = set()
    for m in re.finditer(r"(?<![\w.$])(L`|L\(|nt\(|plural\()", src):
        call, i = m.group(1), m.end()
        line = src[src.rfind("\n", 0, m.start()) + 1:m.start()]
        if re.match(r"\s*(//|\*)", line) or re.search(r"\s// ", line):  # commentaire
            continue
        if call == "L`":
            parts, _ = _read_template(src, i - 1)
            keys.add("".join(p if n == 0 else "{%d}%s" % (n - 1, p) for n, p in enumerate(parts)))
        elif call == "L(":
            k = _literal(src, i)
            if k is not None:
                keys.add(k)
        else:
            i = _skip_expr(src, i, ",)") + 1
            first = _literal(src, i)
            if call == "plural(":
                if first is not None:
                    keys |= {f"{{n}} {first}", f"{{n}} {first}s"}
                continue
            j = _skip_expr(src, i, ",)") + 1
            keys |= {k for k in (first, _literal(src, j)) if k is not None}
    return keys


def test_textes_des_scripts_traduits():
    keys = set()
    for name in ("app.js", "login.js"):
        keys |= js_keys((STATIC / name).read_text("utf-8"))
    assert len(keys) > 600
    missing = sorted(k for k in keys if k not in DATA["js"])
    assert not missing, missing
    # Chaque « {x} » de la clé se retrouve dans la traduction.
    bad = [k for k in keys if set(re.findall(r"\{\w+\}", k)) != set(re.findall(r"\{\w+\}", DATA["js"][k]))]
    assert not bad, bad


def _has_words(s: str) -> bool:
    return bool(re.search(r"[A-Za-zÀ-ÿ]{2}", s))


@pytest.mark.parametrize("page", ["index.html", "login.html", "offline.html"])
def test_textes_des_pages_traduits(page):
    html = (STATIC / page).read_text("utf-8")
    d, same = DATA["html"], set(DATA["same"])
    for k in sorted((k for k in d if "<" in k), key=len, reverse=True):
        html = html.replace(k, "<i18n>")
    missing = set()
    for kind, raw in i18n.page_parts(html):
        if kind == "text" and re.search(r"<script|<style", raw):
            continue
        key = " ".join(raw.split())
        if _has_words(key) and key not in d and key not in same:
            missing.add(key)
    # Le contenu des balises <script> et <style> n'est pas du texte.
    missing = {m for m in missing if not m.startswith(("{", "(", "const ", "if ", "//", "@", ":root", "*"))}
    assert not missing, sorted(missing)


def test_textes_du_serveur_traduits():
    keys, calls = set(), []
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str) \
                    and (getattr(node.func, "id", None) == "tr" or getattr(node.func, "attr", None) == "tr"):
                keys.add(node.args[0].value)
                if not any(k.arg is None for k in node.keywords):
                    calls.append((node.args[0].value, {k.arg for k in node.keywords}))
    assert len(keys) > 150
    missing = sorted(k for k in keys if k not in DATA["server"])
    assert not missing, missing
    # La traduction ne demande que des « {x} » donnés à l'appel (tr(…, x=…)).
    assert not [c for c in calls if set(re.findall(r"\{(\w+)\}", DATA["server"].get(c[0], ""))) - c[1]]


def test_journal_des_nouveautes_traduit():
    assert all(it.get("en") for e in changelog.ENTRIES for it in e["items"])


# --- pages et réglage --------------------------------------------------------------
def test_page_dans_la_langue_du_navigateur(client):
    en = client.get("/", headers={"Accept-Language": "en-US,en;q=0.9"})
    assert '<html lang="en">' in en.text and 'id="i18n"' in en.text and ">Settings<" in en.text
    assert "Accept-Language" in en.headers["vary"]
    fr = client.get("/", headers={"Accept-Language": "fr-FR"})
    assert '<html lang="fr">' in fr.text and 'id="i18n"' not in fr.text and ">Réglages<" in fr.text
    assert db.meta_get("lang_seen") == "fr"
    i = en.text.index('id="i18n"')
    assert i < en.text.index('src="/static/app.js')
    json.loads(en.text[en.text.index(">", i) + 1:en.text.index("</script>", i)])


def test_page_de_connexion_traduite(client, anonymous):
    r = client.get("/login", headers={"Accept-Language": "en"})
    assert '<html lang="en">' in r.text and 'id="i18n"' in r.text


def test_reglage_du_compte(client):
    h = {"Accept-Language": "en-US"}
    assert client.get("/api/account", headers=h).json()["lang"] == "auto"
    assert client.post("/api/account/lang", json={"lang": "fr"}, headers=h).json() == {"lang": "fr"}
    a = client.get("/api/account", headers=h).json()
    assert (a["lang"], a["lang_now"]) == ("fr", "fr")
    assert '<html lang="fr">' in client.get("/", headers=h).text
    r = client.post("/api/account/lang", json={"lang": "de"}, headers=h)
    assert r.status_code == 400
    assert "Langue inconnue" in r.text
    client.post("/api/account/lang", json={"lang": "en"})
    assert '<html lang="en">' in client.get("/", headers={"Accept-Language": "fr"}).text
    assert i18n.background() == "en"


def test_erreur_et_nouveautes_en_anglais(client):
    h = {"Accept-Language": "en"}
    r = client.post("/api/account/lang", json={"lang": "xx"}, headers=h)
    assert r.json()["detail"] == "Unknown language"
    news = client.get("/api/news", headers=h).json()
    first = changelog.ENTRIES[0]["items"][0]
    assert news["entries"][0]["items"][0]["text"] == first["en"]
    assert "en" not in news["entries"][0]["items"][0]
    fr = client.get("/api/news", headers={"Accept-Language": "fr"}).json()
    assert fr["entries"][0]["items"][0]["text"] == first["text"]
