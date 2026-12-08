"""Analyse des pages ThePosterDB (sans réseau, testable seul).

Structure relevée sur le vrai site (décembre 2026) :
- recherche `/search?term=…&section=movies|shows` : un lien par titre,
  `<a class="btn btn-dark-lighter …" href="…/posters/{ID_TITRE}"><strong>Dune</strong> (2021)</a>` ;
- page d'un titre `/posters/{ID_TITRE}` (`?season=N` pour une saison, `?page=2` pour la suite, 24 affiches par page) :
  une carte par affiche, `<div class="overlay …" data-poster-id='{ID_AFFICHE}' data-poster-type='movie'>`, avec
  le titre `<p class="… text-break">Dune (2021)</p>`, l'artiste `by <a href="…/user/{NOM}">` et une vignette
  `https://images.theposterdb.com/…/optimized/….jpg` dans la balise `<picture>` qui précède.
L'image en pleine résolution s'obtient avec `/api/assets/{ID_AFFICHE}`.
Si le site change, c'est ce fichier qu'il faut adapter (le connecteur enregistre la dernière page lue)."""
import re
from html.parser import HTMLParser

TITLE_HREF = re.compile(r"^(?:https://theposterdb\.com)?/posters/(\d+)$")
USER_HREF = re.compile(r"^(?:https://theposterdb\.com)?/user/([^/?#]+)$")
THUMB = re.compile(r"^https://images\.theposterdb\.com/[\w./%-]+\.(?:jpe?g|webp)$")
YEAR = re.compile(r"\((\d{4})\)")


class _Search(HTMLParser):
    """Résultats d'une recherche : [{id, title, year}] (id = identifiant du titre, pas d'une affiche)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self._cur: dict | None = None
        self._in_strong = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and "btn-dark-lighter" in (a.get("class") or "").split():
            m = TITLE_HREF.match(a.get("href") or "")
            if m:
                self._cur = {"id": int(m.group(1)), "title": "", "rest": ""}
        elif tag == "strong" and self._cur is not None:
            self._in_strong = True

    def handle_endtag(self, tag):
        if tag == "strong":
            self._in_strong = False
        elif tag == "a" and self._cur is not None:
            c, self._cur = self._cur, None
            title = " ".join(c["title"].split())
            if title:
                y = YEAR.search(c["rest"])
                self.rows.append({"id": c["id"], "title": title, "year": int(y.group(1)) if y else None})

    def handle_data(self, data):
        if self._cur is not None:
            self._cur["title" if self._in_strong else "rest"] += data


class _Posters(HTMLParser):
    """Affiches d'une page de titre : [{id, kind, raw, user, thumb}]."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self.seen: set[int] = set()
        self._thumb = ""
        self._cur: dict | None = None
        self._field = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "picture":
            self._thumb = ""
        elif tag == "source" and not self._thumb:
            src = (a.get("srcset") or "").split(" ")[0]
            if THUMB.match(src) and src.endswith((".jpg", ".jpeg")):
                self._thumb = src
        elif tag == "div" and a.get("data-poster-id"):
            pid = a["data-poster-id"].strip()
            if pid.isdigit() and int(pid) not in self.seen:
                self.seen.add(int(pid))
                self._cur = {"id": int(pid), "kind": (a.get("data-poster-type") or "").lower(),
                             "raw": "", "user": "", "thumb": self._thumb}
                self.rows.append(self._cur)
            self._thumb = ""
        elif self._cur is not None and tag == "p":
            cls = (a.get("class") or "").split()
            if "text-break" in cls and not self._cur["raw"]:
                self._field = "raw"
        elif self._cur is not None and tag == "a" and not self._cur["user"]:
            m = USER_HREF.match(a.get("href") or "")
            if m:
                self._field = "user"

    def handle_endtag(self, tag):
        if tag in ("p", "a"):
            self._field = ""

    def handle_data(self, data):
        if self._cur is not None and self._field:
            self._cur[self._field] = " ".join((self._cur[self._field] + " " + data).split())


def parse_search(html: str) -> list[dict]:
    """Titres trouvés par une recherche : [{id, title, year}]."""
    p = _Search()
    p.feed(html)
    return p.rows


def parse_posters(html: str) -> list[dict]:
    """Affiches d'une page de titre : [{id, kind, raw, user, thumb}]."""
    p = _Posters()
    p.feed(html)
    return p.rows


NEXT_RE = re.compile(r"""<a\b[^>]*\brel=["']next["'][^>]*>""", re.I)


def has_next(html: str) -> bool:
    """La page a-t-elle une page suivante (lien « rel=next » de la pagination) ?"""
    return bool(NEXT_RE.search(html))
