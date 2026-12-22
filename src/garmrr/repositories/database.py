"""One local SQLite database shared by the ingress and worker processes."""

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS done(id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS deliveries(id TEXT PRIMARY KEY, received REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
    id INTEGER PRIMARY KEY, installation INTEGER, repo TEXT, number INTEGER, kind TEXT,
    state TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0, due REAL DEFAULT 0,
    lease TEXT, expires REAL, error TEXT);
CREATE INDEX IF NOT EXISTS ready ON jobs(state,due);
CREATE INDEX IF NOT EXISTS scope ON jobs(installation,repo,number,state);
CREATE TABLE IF NOT EXISTS runs(
    id TEXT PRIMARY KEY, path TEXT, sha TEXT, status TEXT, created REAL,
    report TEXT, published INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS reviewed(path TEXT PRIMARY KEY, sha TEXT);
CREATE TABLE IF NOT EXISTS helped(id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS answered(id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS feedback(
    comment_id INTEGER PRIMARY KEY, repo TEXT, path TEXT, body TEXT, verdict TEXT);
CREATE TABLE IF NOT EXISTS receipts(delivery TEXT PRIMARY KEY, job INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS recovered_jobs(job INTEGER PRIMARY KEY);
"""


@contextmanager
def connect():
    path = Path(os.getenv("STATE_DB", "reviews.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        yield db
