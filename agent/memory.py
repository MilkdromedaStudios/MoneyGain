"""SQLite persistence: per-provider usage and cooldowns, posts, and an event log."""
import json
import sqlite3
import time
from datetime import date
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage (
    provider TEXT, day TEXT, requests INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0,
    PRIMARY KEY (provider, day));
CREATE TABLE IF NOT EXISTS provider_state (
    provider TEXT PRIMARY KEY, cooldown_until REAL DEFAULT 0, fail_count INTEGER DEFAULT 0,
    last_error TEXT);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT UNIQUE, title TEXT, topic TEXT,
    score REAL, status TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS events (ts REAL, kind TEXT, detail TEXT);
"""


class Memory:
    def __init__(self, path="data/agent.db"):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    # ---- usage ----
    def add_usage(self, provider, tokens=0):
        day = date.today().isoformat()
        self.db.execute(
            "INSERT INTO usage(provider, day, requests, tokens) VALUES (?,?,1,?) "
            "ON CONFLICT(provider, day) DO UPDATE SET requests=requests+1, tokens=tokens+?",
            (provider, day, tokens, tokens))
        self.db.commit()

    def requests_today(self, provider):
        row = self.db.execute("SELECT requests FROM usage WHERE provider=? AND day=?",
                              (provider, date.today().isoformat())).fetchone()
        return row[0] if row else 0

    def usage_today(self):
        return self.db.execute("SELECT provider, requests, tokens FROM usage WHERE day=?",
                               (date.today().isoformat(),)).fetchall()

    # ---- provider health ----
    def get_state(self, provider):
        row = self.db.execute(
            "SELECT cooldown_until, fail_count, last_error FROM provider_state WHERE provider=?",
            (provider,)).fetchone()
        return row or (0.0, 0, None)

    def set_state(self, provider, cooldown_until, fail_count, last_error=None):
        self.db.execute(
            "INSERT OR REPLACE INTO provider_state VALUES (?,?,?,?)",
            (provider, cooldown_until, fail_count, last_error))
        self.db.commit()

    # ---- posts ----
    def add_post(self, slug, title, topic, score, status):
        self.db.execute(
            "INSERT OR REPLACE INTO posts(slug, title, topic, score, status, created_at) "
            "VALUES (?,?,?,?,?,?)", (slug, title, topic, score, status, time.time()))
        self.db.commit()

    def titles(self, limit=200):
        return [r[0] for r in self.db.execute(
            "SELECT title FROM posts ORDER BY created_at DESC LIMIT ?", (limit,))]

    def published_today(self):
        start = time.mktime(date.today().timetuple())
        return self.db.execute(
            "SELECT COUNT(*) FROM posts WHERE status='published' AND created_at>=?",
            (start,)).fetchone()[0]

    def recent_posts(self, limit=10):
        return self.db.execute(
            "SELECT title, score, status, created_at FROM posts ORDER BY created_at DESC LIMIT ?",
            (limit,)).fetchall()

    # ---- events ----
    def log(self, kind, **detail):
        self.db.execute("INSERT INTO events VALUES (?,?,?)",
                        (time.time(), kind, json.dumps(detail, default=str)[:4000]))
        self.db.commit()
