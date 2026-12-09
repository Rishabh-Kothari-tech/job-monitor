"""SQLite storage: seen jobs, per-source health, ATS provider cache, run history."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .dedup import content_key, url_key
from .models import Job, ScoreResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            INTEGER PRIMARY KEY,
    url_key       TEXT UNIQUE NOT NULL,
    content_key   TEXT NOT NULL,
    source        TEXT NOT NULL,
    title         TEXT,
    company       TEXT,
    location      TEXT,
    url           TEXT,
    score         INTEGER,
    matched       TEXT,
    rejected      TEXT,
    status        TEXT NOT NULL DEFAULT 'seen',   -- seen | notified | seeded | suppressed
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_content ON jobs(content_key, first_seen);
CREATE INDEX IF NOT EXISTS idx_jobs_last_seen ON jobs(last_seen);

CREATE TABLE IF NOT EXISTS source_health (
    source               TEXT PRIMARY KEY,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error           TEXT,
    last_success         TEXT,
    last_failure         TEXT,
    alerted              INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ats_cache (
    slug        TEXT PRIMARY KEY,
    provider    TEXT,              -- greenhouse | lever | ashby | NULL (not found)
    checked_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id        INTEGER PRIMARY KEY,
    runner    TEXT,
    started   TEXT,
    finished  TEXT,
    stats     TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path = ":memory:", content_dedup_days: int = 30):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.content_dedup_days = content_dedup_days
        self._shared_attached = False

    @classmethod
    def scratch_copy(cls, path: str | Path, content_dedup_days: int = 30) -> "Store":
        """In-memory copy of an existing DB, so a dry run can't change real state."""
        store = cls(":memory:", content_dedup_days)
        if Path(path).exists():
            src = sqlite3.connect(str(path))
            src.backup(store.conn)
            src.close()
            store.conn.executescript(SCHEMA)
        return store

    def recent(self, days: int = 7, min_score: int = 0) -> list[sqlite3.Row]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        return self.conn.execute(
            """SELECT * FROM jobs WHERE first_seen >= ? AND score >= ? AND rejected IS NULL
               ORDER BY score DESC, first_seen DESC LIMIT 100""",
            (cutoff, min_score),
        ).fetchall()

    # ── shared state (local runner reads GitHub's DB to avoid cross-source repeats) ──
    def attach_shared(self, path: str | Path) -> bool:
        if not Path(path).exists():
            return False
        self.conn.execute("ATTACH DATABASE ? AS shared", (str(path),))
        self._shared_attached = True
        return True

    # ── dedup ──
    def is_seen(self, job: Job) -> bool:
        uk = url_key(job.url)
        ck = content_key(job.company, job.title)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=self.content_dedup_days)).isoformat()
        q_url = "SELECT 1 FROM {db}.jobs WHERE url_key = ? LIMIT 1"
        q_content = "SELECT 1 FROM {db}.jobs WHERE content_key = ? AND first_seen >= ? LIMIT 1"
        dbs = ["main"] + (["shared"] if self._shared_attached else [])
        for db in dbs:
            if self.conn.execute(q_url.format(db=db), (uk,)).fetchone():
                if db == "main":
                    self.conn.execute("UPDATE jobs SET last_seen = ? WHERE url_key = ?", (now_iso(), uk))
                return True
            if self.conn.execute(q_content.format(db=db), (ck, cutoff)).fetchone():
                return True
        return False

    def record(self, job: Job, result: ScoreResult | None, status: str) -> None:
        ts = now_iso()
        self.conn.execute(
            """INSERT OR IGNORE INTO jobs
               (url_key, content_key, source, title, company, location, url, score, matched, rejected,
                status, first_seen, last_seen)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                url_key(job.url), content_key(job.company, job.title), job.source, job.title, job.company,
                job.location, job.url, result.total if result else None,
                ",".join(result.matched_skills) if result else None,
                result.rejected if result else None, status, ts, ts,
            ),
        )

    def set_status(self, job: Job, status: str) -> None:
        self.conn.execute("UPDATE jobs SET status = ? WHERE url_key = ?", (status, url_key(job.url)))

    def prune(self, days: int) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        return self.conn.execute("DELETE FROM jobs WHERE last_seen < ?", (cutoff,)).rowcount

    # ── source health ──
    def health(self, source: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM source_health WHERE source = ?", (source,)).fetchone()

    def has_succeeded_before(self, source: str) -> bool:
        row = self.health(source)
        return bool(row and row["last_success"])

    def mark_success(self, source: str) -> bool:
        """Returns True if the source was previously in an alerted failure state (i.e. recovered)."""
        row = self.health(source)
        recovered = bool(row and row["alerted"])
        self.conn.execute(
            """INSERT INTO source_health (source, consecutive_failures, last_success, alerted)
               VALUES (?, 0, ?, 0)
               ON CONFLICT(source) DO UPDATE SET consecutive_failures = 0, last_success = excluded.last_success,
               alerted = 0""",
            (source, now_iso()),
        )
        return recovered

    def mark_failure(self, source: str, error: str) -> int:
        self.conn.execute(
            """INSERT INTO source_health (source, consecutive_failures, last_error, last_failure)
               VALUES (?, 1, ?, ?)
               ON CONFLICT(source) DO UPDATE SET consecutive_failures = consecutive_failures + 1,
               last_error = excluded.last_error, last_failure = excluded.last_failure""",
            (source, error[:500], now_iso()),
        )
        return self.health(source)["consecutive_failures"]

    def mark_alerted(self, source: str) -> None:
        self.conn.execute("UPDATE source_health SET alerted = 1 WHERE source = ?", (source,))

    # ── ATS provider cache ──
    def ats_lookup(self, slug: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM ats_cache WHERE slug = ?", (slug,)).fetchone()

    def ats_store(self, slug: str, provider: str | None) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO ats_cache (slug, provider, checked_at) VALUES (?,?,?)",
            (slug, provider, now_iso()),
        )

    # ── runs ──
    def log_run(self, runner: str, started: str, stats: dict) -> None:
        self.conn.execute(
            "INSERT INTO runs (runner, started, finished, stats) VALUES (?,?,?,?)",
            (runner, started, now_iso(), json.dumps(stats)),
        )
        self.conn.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT 500)")

    def stats(self) -> dict:
        c = self.conn
        return {
            "jobs_total": c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
            "notified": c.execute("SELECT COUNT(*) FROM jobs WHERE status='notified'").fetchone()[0],
            "by_source": dict(c.execute("SELECT source, COUNT(*) FROM jobs GROUP BY source").fetchall()),
            "health": [dict(r) for r in c.execute("SELECT * FROM source_health ORDER BY source")],
        }

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()
