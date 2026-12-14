"""SQLite storage for the human support queue and ingestion checkpoints."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class State:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS escalations (
                    id INTEGER PRIMARY KEY,
                    question TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    evidence TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    resolution TEXT
                );
                CREATE TABLE IF NOT EXISTS indexed_articles (
                    scope TEXT NOT NULL,
                    url TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    PRIMARY KEY (scope, url)
                );
                CREATE TABLE IF NOT EXISTS image_descriptions (
                    version TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    description TEXT NOT NULL,
                    PRIMARY KEY (version, digest)
                );
                CREATE TABLE IF NOT EXISTS image_request_usage (
                    utc_day TEXT PRIMARY KEY,
                    requests INTEGER NOT NULL CHECK(requests >= 0)
                );
                CREATE TABLE IF NOT EXISTS empty_images (id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS filtered_images (
                    id TEXT PRIMARY KEY,
                    digest TEXT,
                    reason TEXT NOT NULL,
                    filtered_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS website_articles (
                    scope TEXT NOT NULL,
                    url TEXT NOT NULL,
                    lastmod TEXT,
                    checked_at TEXT,
                    article TEXT,
                    retry_at TEXT,
                    error TEXT,
                    PRIMARY KEY (scope, url)
                );
                CREATE TABLE IF NOT EXISTS ingestion_runs (
                    id INTEGER PRIMARY KEY,
                    scope TEXT NOT NULL,
                    summary TEXT NOT NULL
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def record(row):
        result = dict(row)
        result["evidence"] = json.loads(result["evidence"])
        return result

    def create(self, question, reason, evidence):
        with self.connect() as db:
            cursor = db.execute(
                "INSERT INTO escalations (question, reason, evidence, timestamp) VALUES (?, ?, ?, ?)",
                (question, reason, json.dumps(evidence), utc_now()),
            )
            return self.record(db.execute(
                "SELECT * FROM escalations WHERE id = ?", (cursor.lastrowid,)
            ).fetchone())

    def list(self, status, limit, offset):
        with self.connect() as db:
            return [self.record(row) for row in db.execute(
                "SELECT * FROM escalations WHERE (? IS NULL OR status = ?) "
                "ORDER BY id DESC LIMIT ? OFFSET ?", (status, status, limit, offset)
            )]

    def resolve(self, record_id, resolution):
        with self.connect() as db:
            db.execute(
                "UPDATE escalations SET status = 'resolved', resolution = ? "
                "WHERE id = ? AND status = 'open'", (resolution, record_id)
            )
            row = db.execute("SELECT * FROM escalations WHERE id = ?", (record_id,)).fetchone()
            return self.record(row) if row else None

    def hashes(self, scope):
        with self.connect() as db:
            return dict(db.execute(
                "SELECT url, digest FROM indexed_articles WHERE scope = ?", (scope,)
            ).fetchall())

    def checkpoint(self, scope, url, digest):
        with self.connect() as db:
            if digest is None:
                db.execute("DELETE FROM indexed_articles WHERE scope = ? AND url = ?", (scope, url))
            else:
                db.execute("INSERT OR REPLACE INTO indexed_articles VALUES (?, ?, ?)", (scope, url, digest))

    def image_description(self, version, digest):
        with self.connect() as db:
            row = db.execute(
                "SELECT description FROM image_descriptions WHERE version = ? AND digest = ?",
                (version, digest),
            ).fetchone()
            return row[0] if row else None

    def save_image_description(self, version, digest, text):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO image_descriptions VALUES (?, ?, ?)", (version, digest, text))

    def empty_image_ids(self):
        with self.connect() as db:
            return {row[0] for row in db.execute("SELECT id FROM empty_images")}

    def mark_empty_image(self, image_id):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO empty_images VALUES (?)", (image_id,))

    def filtered_image_ids(self):
        with self.connect() as db:
            return {row[0] for row in db.execute("SELECT id FROM filtered_images")}

    def filtered_image_reasons(self):
        with self.connect() as db:
            return dict(db.execute("SELECT id, reason FROM filtered_images").fetchall())

    def mark_filtered_image(self, image_id, reason, digest=None):
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO filtered_images VALUES (?, ?, ?, ?)",
                (image_id, digest, reason, utc_now()),
            )

    def clear_filtered_image(self, image_id):
        with self.connect() as db:
            db.execute("DELETE FROM filtered_images WHERE id = ?", (image_id,))

    def reserve_image_request(self, daily_budget, utc_day=None):
        """Atomically reserve one physical vision request before sending it."""
        if not isinstance(daily_budget, int) or daily_budget < 0:
            raise ValueError("Image request budget must be a nonnegative integer")
        day = utc_day or datetime.now(timezone.utc).date().isoformat()
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT requests FROM image_request_usage WHERE utc_day = ?", (day,)
            ).fetchone()
            used = row[0] if row else 0
            if used >= daily_budget:
                db.rollback()
                return False
            db.execute(
                "INSERT INTO image_request_usage VALUES (?, 1) ON CONFLICT(utc_day) "
                "DO UPDATE SET requests = requests + 1", (day,),
            )
            db.commit()
            return True
        finally:
            db.close()

    def image_requests_used(self, utc_day=None):
        day = utc_day or datetime.now(timezone.utc).date().isoformat()
        with self.connect() as db:
            row = db.execute(
                "SELECT requests FROM image_request_usage WHERE utc_day = ?", (day,)
            ).fetchone()
            return row[0] if row else 0

    def website_articles(self, scope):
        with self.connect() as db:
            return {row["url"]: dict(row) for row in db.execute(
                "SELECT * FROM website_articles WHERE scope = ?", (scope,)
            )}

    def save_website_article(self, scope, url, lastmod, article):
        with self.connect() as db:
            db.execute(
                """INSERT INTO website_articles (scope, url, lastmod, checked_at, article)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (scope, url) DO UPDATE SET lastmod=excluded.lastmod,
                   checked_at=excluded.checked_at, article=COALESCE(excluded.article, website_articles.article),
                   retry_at=NULL, error=NULL""",
                (scope, url, lastmod, utc_now(), json.dumps(article) if article is not None else None),
            )

    def save_website_failure(self, scope, url, retry_at, error):
        with self.connect() as db:
            db.execute(
                """INSERT INTO website_articles (scope, url, retry_at, error) VALUES (?, ?, ?, ?)
                   ON CONFLICT (scope, url) DO UPDATE SET retry_at=excluded.retry_at, error=excluded.error""",
                (scope, url, retry_at, error),
            )

    def record_ingestion(self, scope, summary):
        with self.connect() as db:
            db.execute("INSERT INTO ingestion_runs (scope, summary) VALUES (?, ?)", (scope, json.dumps(summary)))

    def last_ingestion(self, scope):
        with self.connect() as db:
            row = db.execute(
                "SELECT summary FROM ingestion_runs WHERE scope = ? ORDER BY id DESC LIMIT 1", (scope,)
            ).fetchone()
            return json.loads(row[0]) if row else None
