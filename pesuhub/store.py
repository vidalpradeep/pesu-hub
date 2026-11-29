"""Local SQLite store: announcements, indexed course materials, downloads, settings."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

DATA_DIR = os.path.join(os.path.expanduser("~"), ".pesu-hub")
DB_PATH = os.path.join(DATA_DIR, "pesu-hub.db")
DEFAULT_DOWNLOAD_DIR = os.path.join(os.path.expanduser("~"), "Documents", "PESU Academy")

DEFAULTS = {
    "download_dir": DEFAULT_DOWNLOAD_DIR,
    "check_minutes": 30,
    "notify": False,              # notifications are opt-in
    "keep_alive": True,
    "auto_download_announcement_files": False,
    "watch_keywords": "club, recruitment, hackathon, workshop, fest, internship, placement, scholarship, rule, regulation, circular",
    "target_attendance": 75,
    "bridge_gap": 2,              # show 1-day and 2-day bridge bunks
    "bridge_alerts": True,        # (only if notifications are on)
    "muted_categories": [],       # announcement categories to hide
    "mute_keywords": "",
    "my_programme": "B.Tech",
    "study_days": 5,              # last N class days kept free for studying
    "grade_bands": "S:90, A:80, B:70, C:60, D:50, E:40",
    "default_lab_marks": 15,      # assumed lab marks (/20) for 5-credit courses
    "absent_alerts": False,
    "gmail_enabled": False,
    "gmail_address": "",
    "gmail_days": 60,
    "seen_news_filter": False,    # News filter intro shown once per person, ever
    "gmail_scope": "pesu OR from:pes.edu OR from:pesu.pes.edu",  # only PESU mail is read
    "seen_version": "",
}

_lock = threading.RLock()


def _conn():
    os.makedirs(DATA_DIR, exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


_db = None


def db():
    global _db
    with _lock:
        if _db is None:
            _db = _conn()
            _init(_db)
        return _db


def _init(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS announcements(
        id TEXT PRIMARY KEY, title TEXT, date TEXT, body TEXT, files TEXT,
        first_seen REAL, is_new INTEGER DEFAULT 1, starred INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS materials(
        doc_id TEXT PRIMARY KEY, url TEXT, title TEXT, ctype TEXT,
        sem TEXT, subject_id TEXT, subject TEXT, unit TEXT, class_title TEXT, class_no TEXT,
        first_seen REAL, downloaded_path TEXT);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS log(ts REAL, kind TEXT, msg TEXT);
    CREATE TABLE IF NOT EXISTS day_overrides(date TEXT PRIMARY KEY, kind TEXT, subjects TEXT);
    CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, value TEXT, ts REAL);
    """)
    c.commit()


# ---------------------------------------------------------------- settings
def get_settings() -> dict:
    with _lock:
        rows = db().execute("SELECT key, value FROM settings").fetchall()
    s = dict(DEFAULTS)
    for r in rows:
        try:
            s[r["key"]] = json.loads(r["value"])
        except Exception:
            s[r["key"]] = r["value"]
    return s


def set_settings(values: dict):
    with _lock:
        for k, v in values.items():
            if k in DEFAULTS or k in ("username", "display_name", "last_sem"):
                db().execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (k, json.dumps(v)))
        db().commit()


def log(kind: str, msg: str):
    with _lock:
        db().execute("INSERT INTO log VALUES(?,?,?)", (time.time(), kind, msg))
        db().execute("DELETE FROM log WHERE ts < ?", (time.time() - 14 * 86400,))
        db().commit()


def recent_log(n=50):
    with _lock:
        return [dict(r) for r in db().execute("SELECT * FROM log ORDER BY ts DESC LIMIT ?", (n,))]


# ----------------------------------------------------------- announcements
def upsert_announcements(items: list[dict]) -> list[dict]:
    """Insert announcements; return the ones never seen before."""
    new = []
    with _lock:
        c = db()
        first_run = c.execute("SELECT COUNT(*) FROM announcements").fetchone()[0] == 0
        for it in items:
            row = c.execute("SELECT id FROM announcements WHERE id=?", (it["id"],)).fetchone()
            if row:
                c.execute("UPDATE announcements SET title=?, date=?, body=?, files=? WHERE id=?",
                          (it["title"], it["date"], it["body"], json.dumps(it["files"]), it["id"]))
            else:
                c.execute("INSERT INTO announcements(id,title,date,body,files,first_seen,is_new) VALUES(?,?,?,?,?,?,?)",
                          (it["id"], it["title"], it["date"], it["body"], json.dumps(it["files"]),
                           time.time(), 0 if first_run else 1))
                if not first_run:
                    new.append(it)
        c.commit()
    return new


def list_announcements(q: str | None = None) -> list[dict]:
    sql = "SELECT * FROM announcements"
    args = []
    if q:
        sql += " WHERE title LIKE ? OR body LIKE ? OR files LIKE ?"
        args = [f"%{q}%"] * 3
    sql += " ORDER BY CAST(id AS INTEGER) DESC, first_seen DESC"
    with _lock:
        rows = [dict(r) for r in db().execute(sql, args)]
    for r in rows:
        r["files"] = json.loads(r["files"] or "[]")
    return rows


def mark_announcements_read():
    with _lock:
        db().execute("UPDATE announcements SET is_new=0")
        db().commit()


def toggle_star(ann_id: str):
    with _lock:
        db().execute("UPDATE announcements SET starred = 1 - starred WHERE id=?", (ann_id,))
        db().commit()


# --------------------------------------------------------------- materials
def upsert_material(m: dict) -> bool:
    with _lock:
        c = db()
        exists = c.execute("SELECT 1 FROM materials WHERE doc_id=?", (m["doc_id"],)).fetchone()
        if exists:
            c.execute("""UPDATE materials SET url=?, title=?, ctype=?, sem=?, subject_id=?, subject=?, unit=?,
                         class_title=?, class_no=? WHERE doc_id=?""",
                      (m["url"], m["title"], m["ctype"], m["sem"], m["subject_id"], m["subject"], m["unit"],
                       m["class_title"], m["class_no"], m["doc_id"]))
        else:
            c.execute("""INSERT INTO materials(doc_id,url,title,ctype,sem,subject_id,subject,unit,class_title,class_no,first_seen)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                      (m["doc_id"], m["url"], m["title"], m["ctype"], m["sem"], m["subject_id"], m["subject"],
                       m["unit"], m["class_title"], m["class_no"], time.time()))
        c.commit()
        return not exists


def list_materials(subject_id: str | None = None, q: str | None = None) -> list[dict]:
    sql = "SELECT * FROM materials WHERE 1=1"
    args = []
    if subject_id:
        sql += " AND subject_id=?"
        args.append(subject_id)
    if q:
        sql += " AND (title LIKE ? OR subject LIKE ? OR unit LIKE ? OR class_title LIKE ?)"
        args += [f"%{q}%"] * 4
    sql += " ORDER BY subject, unit, CAST(class_no AS INTEGER), ctype"
    with _lock:
        return [dict(r) for r in db().execute(sql, args)]


def get_material(doc_id: str) -> dict | None:
    with _lock:
        r = db().execute("SELECT * FROM materials WHERE doc_id=?", (doc_id,)).fetchone()
    return dict(r) if r else None


def set_downloaded(doc_id: str, path: str):
    with _lock:
        db().execute("UPDATE materials SET downloaded_path=? WHERE doc_id=?", (path, doc_id))
        db().commit()


# ------------------------------------------------- attendance planner data
def get_overrides() -> dict:
    """{date: {"kind": "holiday"|"bunk"|"class", "subjects": [subject_id, ...]}}"""
    with _lock:
        rows = db().execute("SELECT * FROM day_overrides").fetchall()
    return {r["date"]: {"kind": r["kind"], "subjects": json.loads(r["subjects"] or "[]")} for r in rows}


def set_override(date: str, kind: str | None, subjects: list | None = None):
    with _lock:
        if not kind:
            db().execute("DELETE FROM day_overrides WHERE date=?", (date,))
        else:
            db().execute("INSERT OR REPLACE INTO day_overrides VALUES(?,?,?)",
                         (date, kind, json.dumps(subjects or [])))
        db().commit()


def cache_get(key: str, max_age: float | None = None):
    with _lock:
        r = db().execute("SELECT value, ts FROM cache WHERE key=?", (key,)).fetchone()
    if not r or (max_age is not None and time.time() - r["ts"] > max_age):
        return None
    return json.loads(r["value"])


def cache_set(key: str, value):
    with _lock:
        db().execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, json.dumps(value), time.time()))
        db().commit()


# ----------------------------------------------------------- sign out
PERSONAL_SETTINGS = ("username", "display_name", "last_sem", "gmail_enabled", "gmail_address")


def clear_personal():
    """Remove everything about the signed-in student from this PC.
    Keeps only app preferences (filters, notification switches, download folder...).
    Files already downloaded to the downloads folder are left alone."""
    with _lock:
        c = db()
        c.execute("DELETE FROM cache")            # attendance, results/marks, timetable, calendar, what-if, Gmail forms
        c.execute("DELETE FROM day_overrides")    # bunk plan / holidays marked
        c.execute("DELETE FROM announcements")
        c.execute("DELETE FROM materials")
        c.execute("DELETE FROM log")
        c.executemany("DELETE FROM settings WHERE key=?", [(k,) for k in PERSONAL_SETTINGS])
        c.commit()
        c.execute("VACUUM")                       # really wipe the freed space in the file
