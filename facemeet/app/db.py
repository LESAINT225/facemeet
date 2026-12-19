"""SQLite : une connexion par thread, mode WAL."""
import sqlite3
import threading
from contextlib import contextmanager

from .config import DB_PATH

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS photographers (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  pw_hash TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, photographer_id INTEGER NOT NULL REFERENCES photographers(id) ON DELETE CASCADE,
  name TEXT NOT NULL, event_date TEXT, token TEXT UNIQUE NOT NULL, access_code TEXT,
  retention_days INTEGER NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL,
  searches INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS photos (
  id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  filename TEXT NOT NULL, ext TEXT NOT NULL, sha256 TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',      -- pending | done | error
  error TEXT, width INTEGER, height INTEGER, n_faces INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0,           -- 1 = signalée par un participant, exclue des recherches
  created_at REAL NOT NULL, UNIQUE(event_id, sha256)
);
CREATE TABLE IF NOT EXISTS faces (
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  event_id INTEGER NOT NULL, embedding BLOB NOT NULL, bbox TEXT, score REAL
);
CREATE INDEX IF NOT EXISTS idx_faces_event ON faces(event_id);
CREATE INDEX IF NOT EXISTS idx_photos_event ON photos(event_id);
CREATE TABLE IF NOT EXISTS tickets (            -- droit de consulter/télécharger une liste de photos (pas de donnée biométrique)
  token TEXT PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  photo_ids TEXT NOT NULL, expires_at REAL NOT NULL
);
"""


def conn() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.c = c
    return c


@contextmanager
def tx():
    c = conn()
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise


def init():
    conn().executescript(SCHEMA)
