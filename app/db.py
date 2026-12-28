"""Stockage SQLite : cache des titres Emby, journal des opérations, modèles de style, décisions."""
import contextvars
import json
import sqlite3
import time
from contextlib import contextmanager

from . import config


@contextmanager
def conn():
    """Connexion le temps d'un bloc « with » : validée (ou annulée sur erreur), puis toujours fermée.
    Plusieurs fils écrivent (scan automatique, lots, requêtes) : on attend jusqu'à 15 s qu'un autre ait fini."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DATA_DIR / "app.db", timeout=15)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


def init() -> None:
    try:  # ancien diagnostic de ThePosterDB : plus écrit (choix du 22 décembre 2026), l'erreur reste dans le journal
        (config.DATA_DIR / "tpdb-last-page.html").unlink(missing_ok=True)
    except OSError:
        pass
    with conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS items(
              id TEXT PRIMARY KEY, type TEXT, name TEXT, original TEXT, year INTEGER,
              path TEXT, tmdb INTEGER, parent_id TEXT, idx INTEGER, library TEXT,
              series_name TEXT, has_primary INTEGER);
            CREATE TABLE IF NOT EXISTS history(
              id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, item_id TEXT, name TEXT,
              source TEXT, mode TEXT, detail TEXT, restored INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS decisions(item_id TEXT PRIMARY KEY, status TEXT);
            CREATE TABLE IF NOT EXISTS presets(name TEXT PRIMARY KEY, style TEXT);
            CREATE TABLE IF NOT EXISTS tpdb_cache(key TEXT PRIMARY KEY, ts REAL, rows TEXT);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS tmdb_match(item_id TEXT PRIMARY KEY, tmdb INTEGER, title TEXT, year INTEGER, ts REAL);
            CREATE TABLE IF NOT EXISTS tmdb_names(key TEXT PRIMARY KEY, title TEXT, year INTEGER, ts REAL);
            CREATE TABLE IF NOT EXISTS poster_watch(item_id TEXT PRIMARY KEY, hid INTEGER, tag_before TEXT, tag TEXT,
              state TEXT, since REAL);
            CREATE TABLE IF NOT EXISTS poster_sig(key TEXT PRIMARY KEY, sig TEXT);
            CREATE TABLE IF NOT EXISTS arr_media(
              service TEXT, arr_id INTEGER, tmdb INTEGER, tvdb INTEGER, title TEXT, year INTEGER, tags TEXT,
              size INTEGER, path TEXT, slug TEXT, names TEXT, PRIMARY KEY(service, arr_id));
            CREATE TABLE IF NOT EXISTS connections(id TEXT PRIMARY KEY, kind TEXT, name TEXT, url TEXT, key TEXT, pos REAL);
            CREATE TABLE IF NOT EXISTS server_items(item_id TEXT, server TEXT, rid TEXT, PRIMARY KEY(item_id, server));
            CREATE TABLE IF NOT EXISTS streaming_cache(key TEXT PRIMARY KEY, ts REAL, offers TEXT);
            CREATE TABLE IF NOT EXISTS media_files(path TEXT PRIMARY KEY, item_id TEXT, size INTEGER, mtime REAL, tech TEXT);
            CREATE INDEX IF NOT EXISTS media_files_item ON media_files(item_id);
            CREATE TABLE IF NOT EXISTS stats_history(day TEXT PRIMARY KEY, ts REAL, data TEXT);
            CREATE TABLE IF NOT EXISTS saved_filters(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, query TEXT);
            CREATE TABLE IF NOT EXISTS scans(
              id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, duration REAL, total INTEGER,
              added INTEGER, removed INTEGER, error TEXT, auto INTEGER);
            CREATE TABLE IF NOT EXISTS events(
              id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, action TEXT, actor TEXT, detail TEXT,
              undo TEXT, undone REAL);
            CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
            """
        )
        _migrate(c)
        _gen_triggers(c)
    with conn() as c:
        # Journal WAL : les lectures (l'interface) n'attendent pas les écritures (scan, lots). Réglage gardé
        # dans le fichier de la base ; posé hors transaction.
        c.execute("PRAGMA journal_mode=WAL")


# --- version des données (audit de performance du 27 décembre 2026) ---------------------------------------------
# Les caches des titres (Médiathèque, Accueil, Statistiques, score) se règlent sur ce compteur, tenu par la base
# elle-même : il change à chaque écriture d'un autre processus aussi. Ces caches suivaient avant toute écriture, et le
# relevé du Journal, qui écrit toutes les 5 minutes, les vidait : 1,1 à 1,6 s pour la page suivante. Seules les tables
# et les notes de « meta » sans effet sur les titres sont écartées : Journal, scans, relevés quotidiens, réponses de
# ThePosterDB, et l'état des tâches de fond. Une table ajoutée plus tard compte d'office.
GEN_SKIP_TABLES = ("events", "scans", "stats_history", "tpdb_cache", "gen")
GEN_SKIP_META = ("arr_journal", "arr_health", "auto_scan_error", "auto_scan_try", "conn_tests", "lang_seen",
                 "news_seen", "news_dismissed", "col_parts", "tags_sync", "analysis", "arrivals")


def _gen_triggers(c) -> None:
    """Déclencheurs du compteur, refaits à chaque démarrage (la liste des exclusions peut avoir changé)."""
    c.execute("CREATE TABLE IF NOT EXISTS gen(id INTEGER PRIMARY KEY CHECK (id = 1), uid TEXT NOT NULL, n INTEGER NOT NULL)")
    c.execute("INSERT OR IGNORE INTO gen VALUES(1, lower(hex(randomblob(8))), 0)")
    for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'gen\\_%' ESCAPE '\\'").fetchall():
        c.execute(f'DROP TRIGGER "{name}"')
    skip = ", ".join(f"'{k}'" for k in GEN_SKIP_META)
    tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'")]
    for t in tables:
        if t in GEN_SKIP_TABLES:
            continue
        for op, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            when = f" WHEN {row}.key NOT IN ({skip})" if t == "meta" else ""
            c.execute(f'CREATE TRIGGER "gen_{t}_{op.lower()}" AFTER {op} ON "{t}"{when} BEGIN UPDATE gen SET n = n + 1; END')


def data_gen() -> tuple:
    """Version des données : (identifiant de la base, compteur). Une base recréée a un autre identifiant."""
    with conn() as c:
        r = c.execute("SELECT uid, n FROM gen").fetchone()
    return (str(config.DATA_DIR), r[0], r[1]) if r else (str(config.DATA_DIR), None, 0)


# --- version du schéma (audit FIAB-04 du 27 décembre 2026) -----------------------------------------------------
# PRAGMA user_version dit quelle version du schéma a écrit la base ; chaque migration la fait avancer d'un cran, dans
# l'ordre, et peut être rejouée sans dommage (une base d'avant ce numéro les rejoue toutes). Ajouter une migration :
# une fonction à la fin de MIGRATIONS, jamais au milieu.
def _columns(c, table: str) -> set[str]:
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def _m1_items_columns(c) -> None:
    """Colonnes ajoutées après coup : date d'ajout dans Emby, première apparition dans Postero, qualité, analyse…"""
    cols = _columns(c, "items")
    for col, kind in (("added", "TEXT"), ("first_seen", "REAL"), ("quality", "TEXT"), ("tvdb", "INTEGER"),
                      ("qkey", "TEXT"), ("qdone", "TEXT"), ("ptag", "TEXT"), ("tech", "TEXT"),
                      ("genres", "TEXT"), ("rating", "REAL")):
        if col not in cols:
            c.execute(f"ALTER TABLE items ADD COLUMN {col} {kind}")
    c.execute("CREATE INDEX IF NOT EXISTS history_item ON history(item_id)")


def _m2_actor(c) -> None:
    """Journal global : qui a agi."""
    for table in ("history", "scans"):
        if "actor" not in _columns(c, table):
            c.execute(f"ALTER TABLE {table} ADD COLUMN actor TEXT")


def _m3_arr_names(c) -> None:
    """Autres titres d'un film ou d'une série de Radarr et Sonarr (26 décembre 2026)."""
    if "names" not in _columns(c, "arr_media"):
        c.execute("ALTER TABLE arr_media ADD COLUMN names TEXT")


MIGRATIONS = [_m1_items_columns, _m2_actor, _m3_arr_names]
SCHEMA_VERSION = len(MIGRATIONS)


def _migrate(c) -> None:
    have = c.execute("PRAGMA user_version").fetchone()[0]
    if have > SCHEMA_VERSION:  # base écrite par une version plus récente (sauvegarde restaurée) : rien n'est défait
        import logging
        logging.getLogger("postero").warning("base de données en version %s, plus récente que cette application (%s)",
                                             have, SCHEMA_VERSION)
        return
    for n, step in enumerate(MIGRATIONS, start=1):
        if n > have:
            step(c)
            c.execute(f"PRAGMA user_version = {n}")


def schema_version() -> int:
    with conn() as c:
        return c.execute("PRAGMA user_version").fetchone()[0]


def meta_get(key: str, default=None):
    with conn() as c:
        r = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def meta_set(key: str, value) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, json.dumps(value)))


# --- journal global : qui agit, événements ---------------------------------------
# « user » : une personne connectée ; « api » : un script (en-tête Basic) ; « scan » : le scan automatique et ce
# qu'il lance. Posé par l'authentification et par le scan automatique, suivi dans les tâches de fond.
ACTOR: contextvars.ContextVar[str] = contextvars.ContextVar("actor", default="user")
EVENTS_DAYS = 365
IP_DAYS = 30  # adresses IP des connexions effacées du journal au bout de 30 jours (audit RGPD-03, minimisation)


def _prune_events(c, now: float) -> None:
    c.execute("DELETE FROM events WHERE ts < ?", (now - EVENTS_DAYS * 86400,))
    c.execute("UPDATE events SET detail = json_remove(detail, '$.ip') WHERE ts < ? AND json_extract(detail, '$.ip') IS NOT NULL",
              (now - IP_DAYS * 86400,))


def add_event(kind: str, action: str, detail: dict, undo: dict | None = None, actor: str | None = None) -> int:
    now = time.time()
    with conn() as c:
        cur = c.execute("INSERT INTO events(ts,kind,action,actor,detail,undo) VALUES(?,?,?,?,?,?)",
                        (now, kind, action, actor or ACTOR.get(), json.dumps(detail, ensure_ascii=False),
                         json.dumps(undo, ensure_ascii=False) if undo else None))
        _prune_events(c, now)
        return cur.lastrowid


def add_events_at(rows: list[tuple]) -> None:
    """Entrées venues d'ailleurs (historique de Radarr et Sonarr), chacune à sa date : (ts, kind, action, actor, detail)."""
    if not rows:
        return
    with conn() as c:
        c.executemany("INSERT INTO events(ts,kind,action,actor,detail) VALUES(?,?,?,?,?)",
                      [(ts, k, a, actor, json.dumps(d, ensure_ascii=False)) for ts, k, a, actor, d in rows])
        _prune_events(c, time.time())


def _event(r) -> dict:
    r = dict(r)
    r["detail"] = json.loads(r["detail"] or "{}")
    r["undo"] = json.loads(r["undo"]) if r["undo"] else None
    return r


def events(since: float) -> list[dict]:
    with conn() as c:
        return [_event(r) for r in c.execute("SELECT * FROM events WHERE ts >= ? ORDER BY id DESC", (since,))]


def get_event(eid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
    return _event(r) if r else None


def event_undone(eid: int) -> None:
    with conn() as c:
        c.execute("UPDATE events SET undone=? WHERE id=?", (time.time(), eid))


# --- scans d'Emby -----------------------------------------------------------
SCANS_KEPT = 100


def add_scan(ts: float, duration: float, total, added, removed, error: str | None, auto: bool) -> None:
    with conn() as c:
        c.execute("INSERT INTO scans(ts,duration,total,added,removed,error,auto,actor) VALUES(?,?,?,?,?,?,?,?)",
                  (ts, duration, total, added, removed, error, int(auto), "scan" if auto else ACTOR.get()))
        c.execute("DELETE FROM scans WHERE id NOT IN (SELECT id FROM scans ORDER BY id DESC LIMIT ?)", (SCANS_KEPT,))


def scans(limit: int = 20) -> list[dict]:
    with conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM scans ORDER BY id DESC LIMIT ?", (limit,))]
    for r in rows:
        r["auto"] = bool(r["auto"])
    return rows


# --- titres ---------------------------------------------------------------
COLS = ("id", "type", "name", "original", "year", "path", "tmdb", "parent_id", "idx", "library",
        "series_name", "has_primary", "added", "first_seen", "quality", "tvdb", "qkey", "qdone", "ptag", "tech", "genres", "rating")


def replace_items(rows: list[dict]) -> None:
    """Remplace la liste des titres par celle du scan. Un titre déjà connu garde sa date de première apparition ;
    un titre nouveau prend la date du jour, sauf au tout premier scan (tout est alors « ancien »).
    Plex : la qualité complète d'un film (qdone, lue dans sa fiche) est gardée tant que ses fichiers (qkey) ne changent pas."""
    now = time.time()
    with conn() as c:
        old = {r[0]: r for r in c.execute("SELECT id, first_seen, quality, qkey, qdone FROM items")}
        first_scan = not old and meta_get("last_scan") is None
        out = []
        for r in rows:
            o = old.get(r["id"])
            r = {"added": "", "quality": "", "tvdb": None, "qkey": "", "qdone": "", "ptag": "", "tech": "", "genres": "",
                 "rating": None, **r,
                 "first_seen": (o[1] or 0) if o else (0 if first_scan else now)}
            if o and r["qkey"] and o[4] == r["qkey"]:
                r["quality"], r["qdone"] = o[2] or "", o[4]
            out.append(r)
        rows = out
        c.execute("DELETE FROM items")
        c.executemany(
            f"INSERT OR REPLACE INTO items({','.join(COLS)}) VALUES({','.join(':' + k for k in COLS)})", rows)


def add_items(rows: list[dict]) -> list[str]:
    """Ajoute des titres arrivés entre deux scans (arrivals.py) ; un titre déjà là n'est pas touché. Rend les
    identifiants ajoutés. Le scan suivant les relit comme les autres."""
    if not rows:
        return []
    now = time.time()
    with conn() as c:
        ids = [r["id"] for r in rows]
        known = {r[0] for r in c.execute(f"SELECT id FROM items WHERE id IN ({','.join('?' * len(ids))})", ids)}
        out = [{"added": "", "quality": "", "tvdb": None, "qkey": "", "qdone": "", "ptag": "", "tech": "", "genres": "", "rating": None,
                **r, "first_seen": now} for r in rows if r["id"] not in known]
        c.executemany(f"INSERT INTO items({','.join(COLS)}) VALUES({','.join(':' + k for k in COLS)})", out)
    return [r["id"] for r in out]


def set_quality(item_id: str, quality: str, qdone: str) -> None:
    with conn() as c:
        c.execute("UPDATE items SET quality=?, qdone=? WHERE id=?", (quality, qdone, item_id))


def set_genres(item_id: str, genres: list[str]) -> None:
    """Genres d'un titre après une fusion (Réglages › Genres) : à jour sans attendre le scan suivant."""
    with conn() as c:
        c.execute("UPDATE items SET genres=? WHERE id=?", ("|".join(genres), item_id))


def set_has_primary(item_id: str, value: int) -> None:
    with conn() as c:
        c.execute("UPDATE items SET has_primary=? WHERE id=?", (int(bool(value)), item_id))


def _with_matches(c, rows: list[dict]) -> list[dict]:
    """Correspondance TMDB choisie à la main dans la fiche : elle remplace le numéro TMDB d'Emby pour tout Postero
    (affiches TMDB, Fanart.tv, affiches importées, lot). Celui d'Emby reste lisible (tmdb_emby)."""
    manual = {r[0]: r for r in c.execute("SELECT item_id, tmdb, title, year FROM tmdb_match")}
    for r in rows:
        r["tmdb_emby"] = r["tmdb"]
        m = manual.get(r["id"])
        if m:
            r["tmdb"], r["tmdb_manual"], r["tmdb_title"], r["tmdb_year"] = m[1], True, m[2], m[3]
    return rows


_ITEMS_CACHE: dict = {}


def all_items() -> list[dict]:
    """Tous les titres. Gardés tant que les données n'ont pas changé (data_gen ; chaque page et chaque filtre les
    relisaient) ; chaque appel rend des copies, que l'appelant peut modifier."""
    key = data_gen()
    if _ITEMS_CACHE.get("key") != key:
        with conn() as c:
            # Ordre de la grille : alphabétique ; une série juste avant ses saisons, rangées par numéro.
            order = "series_name COLLATE NOCASE, CASE type WHEN 'Season' THEN 1 ELSE 0 END, idx, name COLLATE NOCASE"
            rows = _with_matches(c, [dict(r) for r in c.execute(f"SELECT * FROM items ORDER BY {order}")])
        _ITEMS_CACHE.update(key=key, rows=rows)
    return [dict(r) for r in _ITEMS_CACHE["rows"]]


def get_item(item_id: str) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return _with_matches(c, [dict(r)])[0] if r else None


# --- correspondance TMDB choisie à la main ---------------------------------
def set_tmdb_match(item_id: str, tmdb: int | None, title: str = "", year: int | None = None) -> None:
    """Choix gardé par titre (la série pour une saison) ; None revient au numéro d'Emby."""
    with conn() as c:
        if tmdb:
            c.execute("INSERT OR REPLACE INTO tmdb_match VALUES(?,?,?,?,?)", (item_id, tmdb, title, year, time.time()))
        else:
            c.execute("DELETE FROM tmdb_match WHERE item_id=?", (item_id,))


def tmdb_match_ids() -> set[str]:
    with conn() as c:
        return {r[0] for r in c.execute("SELECT item_id FROM tmdb_match")}


TMDB_NAME_DAYS = 30  # nom d'un numéro TMDB (encart de la fiche) gardé 30 jours


def tmdb_name_get(key: str) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT title, year, ts FROM tmdb_names WHERE key=?", (key,)).fetchone()
    return {"title": r[0], "year": r[1]} if r and r[2] > time.time() - TMDB_NAME_DAYS * 86400 else None


def tmdb_name_set(key: str, title: str, year: int | None) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO tmdb_names VALUES(?,?,?,?)", (key, title, year, time.time()))


def libraries() -> list[str]:
    with conn() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT library FROM items ORDER BY library")]


# --- décisions ------------------------------------------------------------
def set_decision(item_id: str, status: str | None) -> None:
    with conn() as c:
        if status:
            c.execute("INSERT OR REPLACE INTO decisions VALUES(?,?)", (item_id, status))
        else:
            c.execute("DELETE FROM decisions WHERE item_id=?", (item_id,))


def decisions() -> dict[str, str]:
    with conn() as c:
        return {r[0]: r[1] for r in c.execute("SELECT item_id,status FROM decisions")}


# --- journal --------------------------------------------------------------
def add_history(item_id: str, name: str, source: str, mode: str, detail: dict) -> int:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO history(ts,item_id,name,source,mode,detail,actor) VALUES(?,?,?,?,?,?,?)",
            (time.time(), item_id, name, source, mode, json.dumps(detail, ensure_ascii=False), ACTOR.get()),
        )
        return cur.lastrowid


def history(limit: int = 200) -> list[dict]:
    with conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM history ORDER BY id DESC LIMIT ?", (limit,))]
    for r in rows:
        r["detail"] = json.loads(r["detail"] or "{}")
    return rows


def all_history() -> list[dict]:
    """Tout le journal, du plus ancien au plus récent."""
    with conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM history ORDER BY id")]
    for r in rows:
        r["detail"] = json.loads(r["detail"] or "{}")
    return rows


def set_detail(hid: int, detail: dict) -> None:
    with conn() as c:
        c.execute("UPDATE history SET detail=? WHERE id=?", (json.dumps(detail, ensure_ascii=False), hid))


def get_history(hid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM history WHERE id=?", (hid,)).fetchone()
    if not r:
        return None
    r = dict(r)
    r["detail"] = json.loads(r["detail"] or "{}")
    return r


def delete_history_for(item_id: str) -> int:
    """Retire du journal toutes les entrées d'un titre (titre disparu d'Emby)."""
    with conn() as c:
        return c.execute("DELETE FROM history WHERE item_id=?", (item_id,)).rowcount


def set_history_detail(hid: int, detail: dict) -> None:
    with conn() as c:
        c.execute("UPDATE history SET detail=? WHERE id=?", (json.dumps(detail, ensure_ascii=False), hid))


def badge_entries() -> list[dict]:
    """Dernière opération de chaque titre, si elle n'est pas annulée et a posé des badges (badges de qualité à refaire)."""
    with conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM history WHERE id IN (SELECT MAX(id) FROM history GROUP BY item_id) AND restored=0 "
            "AND detail LIKE '%badges%'")]
    for r in rows:
        r["detail"] = json.loads(r["detail"] or "{}")
    return rows


def poster_marks(ids: list[str]) -> dict[str, str]:
    """Dernière affiche posée par Postero sur chaque titre (numéro de l'opération, « r » si elle a été annulée) :
    avec l'étiquette d'image du serveur, elle versionne l'adresse de l'affiche (cache du navigateur)."""
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    with conn() as c:
        rows = c.execute(f"SELECT item_id, id, restored FROM history WHERE id IN (SELECT MAX(id) FROM history "
                         f"WHERE item_id IN ({marks}) GROUP BY item_id)", ids).fetchall()
    return {r[0]: f"{r[1]}{'r' if r[2] else ''}" for r in rows}


def mark_restored(hid: int) -> None:
    with conn() as c:
        c.execute("UPDATE history SET restored=1 WHERE id=?", (hid,))


def active_history(item_id: str) -> list[dict]:
    """Opérations non annulées d'un titre, la plus récente d'abord."""
    with conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM history WHERE item_id=? AND restored=0 ORDER BY id DESC", (item_id,))]
    for r in rows:
        r["detail"] = json.loads(r["detail"] or "{}")
    return rows


def applied_entries() -> dict[str, int]:
    """Titres dont la dernière opération n'a pas été annulée, avec le numéro de cette opération."""
    with conn() as c:
        rows = c.execute(
            "SELECT item_id, id, restored FROM history WHERE id IN (SELECT MAX(id) FROM history GROUP BY item_id)"
        ).fetchall()
    return {r[0]: r[1] for r in rows if not r[2]}


# --- affiches remplacées par le serveur (« À reposer ») ----------------------
def watches() -> dict[str, dict]:
    with conn() as c:
        return {r["item_id"]: dict(r) for r in c.execute("SELECT * FROM poster_watch")}


def watch_set(item_id: str, hid: int, tag_before: str, tag: str | None, state: str, since: float | None = None) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO poster_watch VALUES(?,?,?,?,?,?)",
                  (item_id, hid, tag_before, tag, state, since))


def watch_set_many(rows: list[tuple]) -> None:
    """Plusieurs titres d'un coup (premier scan : référence des affiches posées avant le suivi)."""
    with conn() as c:
        c.executemany("INSERT OR REPLACE INTO poster_watch VALUES(?,?,?,?,?,?)", rows)


def watch_delete(item_id: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM poster_watch WHERE item_id=?", (item_id,))


def applied_item_ids() -> set[str]:
    """Titres dont la dernière opération n'a pas été annulée."""
    with conn() as c:
        rows = c.execute(
            "SELECT item_id, restored FROM history WHERE id IN (SELECT MAX(id) FROM history GROUP BY item_id)"
        ).fetchall()
    return {r[0] for r in rows if not r[1]}


# --- empreintes des affiches (ressemblance) ------------------------------------
def sig_get(keys: list[str]) -> dict[str, list]:
    out = {}
    with conn() as c:
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            q = "SELECT key, sig FROM poster_sig WHERE key IN (%s)" % ",".join("?" * len(part))
            out.update({k: json.loads(v) for k, v in c.execute(q, part)})
    return out


def sig_set(rows: dict[str, list]) -> None:
    if rows:
        with conn() as c:
            c.executemany("INSERT OR REPLACE INTO poster_sig(key, sig) VALUES(?,?)",
                          [(k, json.dumps(v)) for k, v in rows.items()])


# --- cache des recherches ThePosterDB ---------------------------------------
def tpdb_cache_get(key: str, max_age: float):
    with conn() as c:
        r = c.execute("SELECT ts, rows FROM tpdb_cache WHERE key=?", (key,)).fetchone()
    if r and time.time() - r["ts"] <= max_age:
        return json.loads(r["rows"])
    return None


def tpdb_cache_put(key: str, rows: list[dict]) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO tpdb_cache VALUES(?,?,?)", (key, time.time(), json.dumps(rows)))


# --- modèles de style -----------------------------------------------------
def presets() -> dict[str, dict]:
    with conn() as c:
        return {r[0]: json.loads(r[1]) for r in c.execute("SELECT name,style FROM presets ORDER BY name")}


def save_preset(name: str, style: dict) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO presets VALUES(?,?)", (name, json.dumps(style)))


def rename_preset(old: str, new: str) -> bool:
    """Renomme un modèle ; False s'il n'existe pas ou si le nouveau nom est déjà pris (par un autre)."""
    with conn() as c:
        if not c.execute("SELECT 1 FROM presets WHERE name=?", (old,)).fetchone():
            return False
        if new != old and c.execute("SELECT 1 FROM presets WHERE name=?", (new,)).fetchone():
            return False
        c.execute("UPDATE presets SET name=? WHERE name=?", (new, old))
    return True


def delete_preset(name: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM presets WHERE name=?", (name,))


# --- Radarr et Sonarr : titres et tags relus à chaque synchronisation (tags.py) ---------------------------
def arr_replace(service: str, rows: list[dict]) -> None:
    with conn() as c:
        c.execute("DELETE FROM arr_media WHERE service=?", (service,))
        c.executemany("INSERT INTO arr_media(service, arr_id, tmdb, tvdb, title, year, tags, size, path, slug, names) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      [(service, r["id"], r["tmdb"], r["tvdb"], r["title"], r["year"], json.dumps(r["tags"]),
                        r["size"], r["path"], r["slug"], json.dumps(r.get("names") or [], ensure_ascii=False)) for r in rows])


def arr_clear(service: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM arr_media WHERE service=?", (service,))


def arr_media() -> list[dict]:
    with conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM arr_media")]
    for r in rows:
        r["tags"] = json.loads(r["tags"] or "[]")
        r["names"] = json.loads(r.get("names") or "[]")
    return rows


# --- Connexions ajoutées (Réglages › Connexions, « Ajouter un service ») : 2ᵉ Radarr, 2ᵉ Sonarr… (conns.py) -------
def conns() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM connections ORDER BY pos, id")]


def conn_put(row: dict) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO connections VALUES(?,?,?,?,?,?)",
                  (row["id"], row["kind"], row["name"], row["url"], row["key"], row.get("pos") or time.time()))


def conn_delete(cid: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM connections WHERE id=?", (cid,))


# --- Serveurs multimédia ajoutés (servers.py) : un titre connu aussi d'un autre serveur, et son identifiant là-bas ---
def mirrors(item_id: str) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT s.server, s.rid FROM server_items s JOIN connections k ON k.id = s.server "
            "WHERE s.item_id=? ORDER BY k.pos, k.id", (item_id,))]


def mirrors_set(server: str, pairs: list[tuple[str, str]]) -> None:
    """Remplace les rapprochements d'un serveur par ceux du scan : [(titre, identifiant sur ce serveur)]."""
    with conn() as c:
        c.execute("DELETE FROM server_items WHERE server=?", (server,))
        c.executemany("INSERT OR REPLACE INTO server_items VALUES(?,?,?)", [(i, server, r) for i, r in pairs])


def media_forget(item_ids: list[str], seasons: dict[str, list[int]], arr: list[tuple[str, int]]) -> None:
    """Titres supprimés (delete.py) : retirés tout de suite de la Médiathèque, avec leurs saisons ; pour une série
    gardée, seulement les saisons effacées. Leurs films et séries de Radarr et Sonarr aussi."""
    with conn() as c:
        for i in item_ids:
            c.execute("DELETE FROM items WHERE id=? OR parent_id=?", (i, i))
            c.execute("DELETE FROM server_items WHERE item_id=?", (i,))
        for sid, nums in seasons.items():
            c.executemany("DELETE FROM items WHERE type='Season' AND parent_id=? AND idx=?", [(sid, n) for n in nums])
        c.executemany("DELETE FROM arr_media WHERE service=? AND arr_id=?", arr)


def server_forget(server: str) -> None:
    """Serveur supprimé : ses rapprochements et les titres que lui seul donnait (« server-2_… »)."""
    pre = server + "_"
    with conn() as c:
        c.execute("DELETE FROM server_items WHERE server=?", (server,))
        c.execute("DELETE FROM items WHERE substr(id, 1, ?) = ?", (len(pre), pre))


def arr_set_tags(service: str, changes: dict[int, list[int]]) -> None:
    with conn() as c:
        c.executemany("UPDATE arr_media SET tags=? WHERE service=? AND arr_id=?",
                      [(json.dumps(t), service, i) for i, t in changes.items()])


def stream_get(key: str, max_age: float):
    with conn() as c:
        r = c.execute("SELECT ts, offers FROM streaming_cache WHERE key=?", (key,)).fetchone()
    if r and time.time() - r["ts"] < max_age:
        return json.loads(r["offers"])
    return None


# --- Mes filtres (Médiathèque) ---------------------------------------------------------------
def filters_list() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT id, name, query FROM saved_filters ORDER BY name COLLATE NOCASE")]


def filter_save(name: str, query: str) -> int:
    """Enregistre un filtre ; un nom déjà pris remplace la requête de ce filtre."""
    with conn() as c:
        c.execute("INSERT INTO saved_filters(name, query) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET query=excluded.query",
                  (name, query))
        return c.execute("SELECT id FROM saved_filters WHERE name=?", (name,)).fetchone()[0]


def filter_delete(fid: int) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM saved_filters WHERE id=?", (fid,)).rowcount > 0


def stream_all(max_age: float) -> dict[str, list[str]]:
    """Toutes les offres de streaming gardées et encore valables (filtre Plateforme de la Médiathèque)."""
    with conn() as c:
        rows = c.execute("SELECT key, offers FROM streaming_cache WHERE ts > ?", (time.time() - max_age,)).fetchall()
    return {r["key"]: json.loads(r["offers"]) for r in rows}


def stream_many(keys: list[str], max_age: float) -> dict[str, list[str]]:
    """Offres gardées et encore valables de plusieurs titres, en une requête (une page de la Médiathèque lisait
    chaque titre à part : 60 connexions ; audit de performance du 27 décembre 2026)."""
    if not keys:
        return {}
    with conn() as c:
        rows = c.execute(f"SELECT key, offers FROM streaming_cache WHERE ts > ? AND key IN ({','.join('?' * len(keys))})",
                         (time.time() - max_age, *keys)).fetchall()
    return {r["key"]: json.loads(r["offers"]) for r in rows}


def stream_put(key: str, offers: list[str]) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO streaming_cache VALUES(?,?,?)", (key, time.time(), json.dumps(offers)))


# --- analyse des fichiers et historique des statistiques -----------------------------------------------------------
_FILES_VERSION = [0]  # change à chaque écriture dans media_files (cache des filtres Fichier)


def files_version() -> int:
    return _FILES_VERSION[0]


def files_all() -> dict[str, dict]:
    """Fichiers vidéo déjà vus : chemin → titre, taille, date, fiche technique (None : pas encore lue)."""
    with conn() as c:
        rows = c.execute("SELECT path, item_id, size, mtime, tech FROM media_files").fetchall()
    return {r[0]: {"item_id": r[1], "size": r[2], "mtime": r[3], "tech": json.loads(r[4]) if r[4] else None} for r in rows}


def file_dates() -> list[tuple[str, float]]:
    """Titre et date de chaque fichier vidéo vu (sans la fiche technique : lecture légère pour l'accueil)."""
    with conn() as c:
        return [(r[0], r[1] or 0) for r in c.execute("SELECT item_id, mtime FROM media_files").fetchall()]


def files_by_item() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for path, r in files_all().items():
        out.setdefault(r["item_id"], []).append({**r, "path": path})
    return out


def files_of_folder(kind: str, path: str, item_id: str) -> list[dict]:
    """Fichiers d'un titre et des autres entrées du même type sur le même dossier (doublon du serveur multimédia)."""
    base = path.rstrip("/\\")
    with conn() as c:
        ids = {item_id} | ({r[0] for r in c.execute("SELECT id FROM items WHERE type=? AND path IN (?,?,?)",
                                                     (kind, base, base + "/", base + "\\"))} if base else set())
        q = ",".join("?" * len(ids))
        rows = c.execute(f"SELECT path, item_id, size, mtime, tech FROM media_files WHERE item_id IN ({q})", tuple(ids)).fetchall()
    return list({r[0]: {"item_id": r[1], "size": r[2], "mtime": r[3], "tech": json.loads(r[4]) if r[4] else None,
                        "path": r[0]} for r in rows}.values())


def file_put(path: str, item_id: str, size: int, mtime: float, tech: dict | None) -> None:
    _FILES_VERSION[0] += 1
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO media_files VALUES(?,?,?,?,?)",
                  (path, item_id, size, mtime, json.dumps(tech) if tech is not None else None))


def files_put(rows: list[tuple]) -> None:
    """Plusieurs fiches d'un coup (chemin, titre, taille, date, fiche) : une seule écriture."""
    _FILES_VERSION[0] += 1
    with conn() as c:
        c.executemany("INSERT OR REPLACE INTO media_files VALUES(?,?,?,?,?)",
                      [(p, i, sz, mt, json.dumps(t) if t is not None else None) for p, i, sz, mt, t in rows])


def files_touch(rows: list[tuple[str, str]]) -> None:
    _FILES_VERSION[0] += 1
    with conn() as c:
        c.executemany("UPDATE media_files SET item_id=? WHERE path=?", [(i, p) for p, i in rows])


def files_forget(paths_) -> None:
    _FILES_VERSION[0] += 1
    with conn() as c:
        c.executemany("DELETE FROM media_files WHERE path=?", [(p,) for p in paths_])


def files_count() -> int:
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM media_files WHERE tech IS NOT NULL").fetchone()[0]


def history_put(day: str, ts: float, data: dict) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO stats_history VALUES(?,?,?)", (day, ts, json.dumps(data)))


def history_points() -> list[dict]:
    with conn() as c:
        rows = c.execute("SELECT day, ts, data FROM stats_history ORDER BY day").fetchall()
    return [{"day": r[0], "ts": r[1], **json.loads(r[2])} for r in rows]
