"""Stockage SQLite : cache des titres Emby, journal des opérations, modèles de style, décisions."""
import json
import sqlite3
import time

from . import config


def conn() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DATA_DIR / "app.db")
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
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
            """
        )


# --- titres ---------------------------------------------------------------
def replace_items(rows: list[dict]) -> None:
    with conn() as c:
        c.execute("DELETE FROM items")
        c.executemany(
            "INSERT OR REPLACE INTO items VALUES(:id,:type,:name,:original,:year,:path,:tmdb,"
            ":parent_id,:idx,:library,:series_name,:has_primary)",
            rows,
        )


def all_items() -> list[dict]:
    with conn() as c:
        # Ordre de la grille : alphabétique ; une série juste avant ses saisons, rangées par numéro.
        order = "series_name COLLATE NOCASE, CASE type WHEN 'Season' THEN 1 ELSE 0 END, idx, name COLLATE NOCASE"
        return [dict(r) for r in c.execute(f"SELECT * FROM items ORDER BY {order}")]


def get_item(item_id: str) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return dict(r) if r else None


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
            "INSERT INTO history(ts,item_id,name,source,mode,detail) VALUES(?,?,?,?,?,?)",
            (time.time(), item_id, name, source, mode, json.dumps(detail, ensure_ascii=False)),
        )
        return cur.lastrowid


def history(limit: int = 200) -> list[dict]:
    with conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM history ORDER BY id DESC LIMIT ?", (limit,))]
    for r in rows:
        r["detail"] = json.loads(r["detail"] or "{}")
    return rows


def get_history(hid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM history WHERE id=?", (hid,)).fetchone()
    if not r:
        return None
    r = dict(r)
    r["detail"] = json.loads(r["detail"] or "{}")
    return r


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


def applied_item_ids() -> set[str]:
    """Titres dont la dernière opération n'a pas été annulée."""
    with conn() as c:
        rows = c.execute(
            "SELECT item_id, restored FROM history WHERE id IN (SELECT MAX(id) FROM history GROUP BY item_id)"
        ).fetchall()
    return {r[0] for r in rows if not r[1]}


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


def delete_preset(name: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM presets WHERE name=?", (name,))
