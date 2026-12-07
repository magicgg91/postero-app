"""Index des affiches : fichiers déposés dans le dossier d'import + affiches distantes de ThePosterDB (si le connecteur est activé).

Le nom est analysé : titre, année « (2019) », saison « Season 1 » / « S01 » / « Saison 2 » / « Specials »,
identifiant TMDB « {tmdb-123} ». Le dossier parent sert de titre si le nom du fichier est générique."""
import re
import unicodedata
from pathlib import Path

EXT = {".jpg", ".jpeg", ".png", ".webp"}
GENERIC = {"poster", "cover", "folder", "default", "season", "affiche", "textless"}
TMDB_RE = re.compile(r"[\[{(]?\btmdb[-_ =:]?(\d+)[\]})]?", re.I)
YEAR_PAREN_RE = re.compile(r"\(((?:19|20)\d{2})\)")
YEAR_BARE_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
# « Season 2 », « Saison 2 » ; « S02 » seulement en majuscule et collé au chiffre (évite « Ocean's 11 »)
SEASON_RE = re.compile(
    r"(?i:(?<![a-z0-9])(?:season|saison)[ ._-]?(\d{1,2})(?![a-z0-9]))|(?<![A-Za-z0-9'’])S(\d{1,2})(?![A-Za-z0-9])"
)
SPECIAL_RE = re.compile(r"(?i:(?<![a-z])(?:specials?|speciaux|spéciaux)(?![a-z]))")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def parse_name(stem: str, parent: str = "") -> dict:
    text = stem.replace("_", " ")
    tmdb = None
    m = TMDB_RE.search(text)
    if m:
        tmdb = int(m.group(1))
    year = None
    ym = YEAR_PAREN_RE.search(text)
    if ym:
        year = int(ym.group(1))
    season = None
    sm = SEASON_RE.search(text)
    if sm:
        season = int(sm.group(1) or sm.group(2))
    elif SPECIAL_RE.search(text):
        season = 0
    # titre = texte avant le premier marqueur (année, saison, tmdb)
    cut, by_year = len(text), False
    for rx in (YEAR_PAREN_RE, TMDB_RE, SEASON_RE, SPECIAL_RE):
        mm = rx.search(text)
        if mm and mm.start() < cut:
            cut, by_year = mm.start(), rx is YEAR_PAREN_RE
    head = text[:cut]
    # « Titre - Poster » : on coupe sur " - " sauf quand l'année suit (« Star Wars: Episode IV - A New Hope (1977) »)
    title = (head if by_year else re.split(r"\s+-\s+", head)[0]).strip(" -.")
    if not year:
        mm = YEAR_BARE_RE.search(title)
        if mm and mm.start() > 0:
            year = int(mm.group(1))
            title = title[: mm.start()].strip(" -.")
    if (not title or norm(title) in GENERIC) and parent:
        p = parse_name(parent)
        title, year = p["title"], year or p["year"]
        tmdb = tmdb or p["tmdb"]
    return {"title": title, "year": year, "season": season, "tmdb": tmdb}


class Index:
    def __init__(self):
        self.root: Path | None = None
        self.local: list[dict] = []
        self.remote: list[dict] = []
        self.by_tmdb: dict[int, list[dict]] = {}
        self.by_title: dict[str, list[dict]] = {}

    @property
    def entries(self) -> list[dict]:
        return self.local + self.remote

    def _reindex(self) -> None:
        self.by_tmdb, self.by_title = {}, {}
        for e in self.entries:
            if e.get("tmdb"):
                self.by_tmdb.setdefault(e["tmdb"], []).append(e)
            self.by_title.setdefault(e["norm"], []).append(e)

    def build(self, root: str) -> int:
        """Indexe les fichiers du dossier d'import. Retourne le nombre de fichiers."""
        self.root = Path(root)
        self.local = []
        if self.root.is_dir():
            for f in sorted(self.root.rglob("*")):
                if not f.is_file() or f.suffix.lower() not in EXT or f.name.startswith("."):
                    continue
                rel = f.relative_to(self.root)
                p = parse_name(f.stem, rel.parent.name if rel.parent != Path(".") else "")
                if p["title"]:
                    self.local.append({"rel": rel.as_posix(), **p, "norm": norm(p["title"])})
        self._reindex()
        return len(self.local)

    def set_remote(self, rows: list[dict]) -> int:
        """Affiches ThePosterDB déjà listées (sans image) : id, kind, title, year, season."""
        self.remote = [
            {"rel": f"tpdb:{r['id']}", "title": r["title"], "year": r["year"], "season": r["season"],
             "tmdb": None, "kind": r["kind"], "norm": norm(r["title"])}
            for r in rows
            if r["kind"] != "Collection" and r["title"]
        ]
        self._reindex()
        return len(self.remote)

    def match(self, item: dict, series: dict | None = None) -> list[dict]:
        """Affiches de l'index qui correspondent au titre Emby, meilleure correspondance d'abord."""
        if item["type"] == "Season":
            if not series:
                return []
            base, want = series, item.get("idx")
        else:
            base, want = item, None
        want_kind = "Movie" if item["type"] == "Movie" else "Show"
        names = {norm(base.get("name")), norm(base.get("original"))} - {""}
        found: dict[str, tuple[int, dict]] = {}

        def add(e, score):
            if e["season"] != want or (e.get("kind") and e["kind"] != want_kind):
                return
            if e["rel"] not in found or found[e["rel"]][0] < score:
                found[e["rel"]] = (score, e)

        if base.get("tmdb"):
            for e in self.by_tmdb.get(base["tmdb"], []):
                add(e, 100)
        for n in names:
            for e in self.by_title.get(n, []):
                if e["year"] and base.get("year"):
                    if e["year"] == base["year"]:
                        add(e, 80)
                else:
                    add(e, 50)
        return [
            {"rel": e["rel"], "title": e["title"], "year": e["year"], "season": e["season"], "score": s,
             "remote": e["rel"].startswith("tpdb:")}
            for s, e in sorted(found.values(), key=lambda x: (-x[0], x[1]["rel"]))
        ]


INDEX = Index()
