"""Analyse des pages de profil ThePosterDB (sans réseau, testable seul).

Structure observée sur la page publique d'un profil : chaque affiche est un lien `/posters/{ID}` dont l'attribut
title vaut « Movie », « Show » ou « Collection » ; le titre « Nom (année) » est un texte placé juste avant les liens
de l'affiche. Cette structure vient d'une lecture du rendu de la page, pas de son HTML brut : si le site change,
c'est ce fichier qu'il faut adapter (le connecteur enregistre la dernière page lue pour le diagnostic)."""
import re
from html.parser import HTMLParser

from .importer import parse_name

KINDS = {"Movie", "Show", "Collection"}
POSTER_HREF = re.compile(r"(?:theposterdb\.com)?/posters?/(\d+)")
UI_TEXT = {"by", "download poster", "posters in set", "previous", "next", "has linked sets", "report", "like", "download", "view"}


class _Page(HTMLParser):
    def __init__(self, user: str):
        super().__init__(convert_charrefs=True)
        self.user = user.lower()
        self.texts: list[str] = []
        self.entries: list[dict] = []
        self.seen: set[int] = set()
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
            return
        if tag != "a":
            return
        a = dict(attrs)
        m = POSTER_HREF.search(a.get("href") or "")
        if not m or a.get("title") not in KINDS:
            return
        pid = int(m.group(1))
        if pid in self.seen:
            return
        title = self._title()
        if not title:  # lien-image placé avant le titre : le lien suivant du même bloc le recevra
            return
        self.seen.add(pid)
        self.entries.append({"id": pid, "kind": a["title"], "raw": title})
        self.texts.clear()

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if self._skip:
            return
        t = " ".join(data.split())
        if t:
            self.texts.append(t)

    def _title(self) -> str:
        for t in reversed(self.texts[-12:]):
            if t.lower() in UI_TEXT or t.lower() == self.user or t.isdigit() or len(t) < 2:
                continue
            return t
        return ""


def parse_page(html: str, user: str) -> list[dict]:
    """Retourne [{id, kind, raw, title, year, season}] pour une page de profil."""
    p = _Page(user)
    p.feed(html)
    out = []
    for e in p.entries:
        n = parse_name(e["raw"])
        out.append({**e, "title": n["title"], "year": n["year"], "season": n["season"]})
    return out
