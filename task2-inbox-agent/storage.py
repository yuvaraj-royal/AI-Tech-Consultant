"""SQLite workflow with immutable draft versions and recorded review decisions."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from typing import get_args

from models import Category
from workflow import classify


AUTONOMOUS_THRESHOLD = 20


def now():
    return datetime.now(timezone.utc).isoformat()


class MissingEmail(Exception):
    pass


class Conflict(Exception):
    pass


class Inbox:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS emails (
                    id INTEGER PRIMARY KEY, seed_key TEXT UNIQUE, sender TEXT NOT NULL,
                    subject TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'new', classification TEXT,
                    draft_version INTEGER NOT NULL DEFAULT 0, approval_blocked INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS drafts (
                    email_id INTEGER NOT NULL REFERENCES emails(id), version INTEGER NOT NULL,
                    body TEXT NOT NULL, kind TEXT NOT NULL, citations TEXT NOT NULL,
                    created_at TEXT NOT NULL, PRIMARY KEY (email_id, version)
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY, email_id INTEGER NOT NULL REFERENCES emails(id),
                    version INTEGER NOT NULL, action TEXT NOT NULL, feedback TEXT, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS simulated_sends (
                    email_id INTEGER PRIMARY KEY, version INTEGER NOT NULL, created_at TEXT NOT NULL,
                    FOREIGN KEY (email_id, version) REFERENCES drafts(email_id, version)
                );
                CREATE TABLE IF NOT EXISTS category_stats (
                    category TEXT PRIMARY KEY, streak INTEGER NOT NULL,
                    eligible INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS category_audit (
                    id INTEGER PRIMARY KEY, category TEXT NOT NULL,
                    email_id INTEGER NOT NULL REFERENCES emails(id), version INTEGER NOT NULL,
                    event TEXT NOT NULL, reason TEXT NOT NULL, streak INTEGER NOT NULL,
                    eligible INTEGER NOT NULL, created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS category_audit_category ON category_audit(category, id);
            """)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def email(db, email_id):
        row = db.execute("SELECT * FROM emails WHERE id = ?", (email_id,)).fetchone()
        if row is None:
            raise MissingEmail
        return Inbox.decode(row, "classification")

    @staticmethod
    def decode(row, *fields):
        result = dict(row)
        result.pop("seed_key", None)
        for field in fields:
            if result[field] is not None:
                result[field] = json.loads(result[field])
        return result

    def add(self, email):
        with self.connect(write=True) as db:
            cursor = db.execute(
                "INSERT INTO emails (sender, subject, body, created_at) VALUES (?, ?, ?, ?)",
                (email.sender, email.subject, email.body, now()),
            )
            return self.email(db, cursor.lastrowid)

    def seed(self, emails):
        with self.connect(write=True) as db:
            db.executemany(
                "INSERT OR IGNORE INTO emails (seed_key, sender, subject, body, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                [(key, email.sender, email.subject, email.body, now()) for key, email in emails],
            )

    def list(self, limit, offset):
        with self.connect() as db:
            return [self.decode(row, "classification") for row in db.execute(
                "SELECT * FROM emails ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
            )]

    def detail(self, email_id):
        with self.connect() as db:
            db.execute("BEGIN")
            email = self.email(db, email_id)
            email["drafts"] = [self.decode(row, "citations") for row in db.execute(
                "SELECT * FROM drafts WHERE email_id = ? ORDER BY version", (email_id,)
            )]
            email["reviews"] = [dict(row) for row in db.execute(
                "SELECT * FROM reviews WHERE email_id = ? ORDER BY id", (email_id,)
            )]
            return email

    def classify(self, email_id, classify):
        with self.connect(write=True) as db:
            email = self.email(db, email_id)
            classification = classify(email["subject"], email["body"])
            db.execute(
                "UPDATE emails SET classification = ?, status = CASE WHEN status = 'new' "
                "THEN 'classified' ELSE status END WHERE id = ?",
                (classification.model_dump_json(), email_id),
            )
            return self.email(db, email_id)

    @staticmethod
    def insert_draft(db, email_id, version, body, kind, citations):
        timestamp = now()
        db.execute(
            "INSERT INTO drafts VALUES (?, ?, ?, ?, ?, ?)",
            (email_id, version, body, kind, json.dumps(citations), timestamp),
        )
        return dict(version=version, body=body, kind=kind, citations=citations, created_at=timestamp)

    def save_generation(self, snapshot, body=None, kind=None, citations=(), *, autonomous=False, reason=None):
        email_id = snapshot["id"]
        with self.connect(write=True) as db:
            email = self.email(db, email_id)
            version = email["draft_version"]
            if (version != snapshot["draft_version"] or email["status"] != snapshot["status"]
                    or email["status"] in {"approved", "simulated_sent"}):
                raise Conflict
            draft = None
            if body is not None:
                version += 1
                draft = self.insert_draft(db, email_id, version, body, kind, citations)
            db.execute(
                "UPDATE emails SET status='needs_review', draft_version=?, approval_blocked=? WHERE id=?",
                (version, body is None, email_id),
            )
            category = email["classification"]["category"]
            # A retry after a failed draft must still pass human review.
            if (email["status"] == "needs_review" and email["approval_blocked"]):
                return draft, False
            if not autonomous or not self.category_state(db, category)[1]:
                return draft, False
            if draft is None or not self.qualifies(db, email, draft):
                self.category_event(db, category, email_id, version, "autonomy_blocked",
                                    reason or "nonqualifying_draft")
                return draft, False
            self.record_send(db, email_id, version)
            self.category_event(db, category, email_id, version, "autonomous_send", "eligible_grounded_draft")
            return draft, True

    def review(self, email_id, review):
        with self.connect(write=True) as db:
            email = self.email(db, email_id)
            version = email["draft_version"]
            if version != review.version or email["status"] == "simulated_sent":
                raise Conflict
            classification = email["classification"] or classify(email["subject"], email["body"]).model_dump()
            if review.action == "edit":
                version += 1
                self.insert_draft(db, email_id, version, review.body, "manual", [])
                status = "needs_review"
            else:
                if email["status"] != "needs_review" or (
                    review.action == "approve" and (not version or email["approval_blocked"])
                ):
                    raise Conflict
                status = "approved" if review.action == "approve" else "rejected"
            db.execute(
                "INSERT INTO reviews (email_id, version, action, feedback, created_at) VALUES (?, ?, ?, ?, ?)",
                (email_id, version, review.action, review.feedback, now()),
            )
            db.execute(
                "UPDATE emails SET status=?, draft_version=?, approval_blocked=?, classification=? WHERE id=?",
                (status, version, False if review.action == "edit" else email["approval_blocked"],
                 json.dumps(classification), email_id),
            )
            if review.action in {"edit", "reject"}:
                self.category_event(db, classification["category"], email_id, version, "reset", review.action)
            return self.email(db, email_id)

    def simulate_send(self, email_id, version):
        with self.connect(write=True) as db:
            email = self.email(db, email_id)
            if version != email["draft_version"] or email["status"] not in {"approved", "simulated_sent"}:
                raise Conflict
            if email["status"] == "simulated_sent":
                return
            draft = self.decode(db.execute(
                "SELECT * FROM drafts WHERE email_id=? AND version=?", (email_id, version)
            ).fetchone(), "citations")
            self.record_send(db, email_id, version)
            classification = email["classification"] or classify(email["subject"], email["body"]).model_dump()
            if self.qualifies(db, email, draft):
                self.category_event(db, classification["category"], email_id, version,
                                    "qualifying_send", "unmodified_approved_draft")
            else:
                self.category_event(db, classification["category"], email_id, version,
                                    "reset", "nonqualifying_manual_send")

    @staticmethod
    def record_send(db, email_id, version):
        db.execute("INSERT INTO simulated_sends VALUES (?, ?, ?)", (email_id, version, now()))
        db.execute("UPDATE emails SET status='simulated_sent' WHERE id=?", (email_id,))

    @staticmethod
    def qualifies(db, email, draft):
        if draft["kind"] != "grounded" or not draft["citations"]:
            return False
        classification = classify(email["subject"], email["body"])
        if classification.risk == "high" or classification.flags:
            return False
        return db.execute(
            "SELECT 1 FROM reviews WHERE email_id=? AND action IN ('edit', 'reject') LIMIT 1",
            (email["id"],),
        ).fetchone() is None

    @staticmethod
    def category_state(db, category):
        row = db.execute("SELECT streak, eligible FROM category_stats WHERE category=?", (category,)).fetchone()
        return (row["streak"], bool(row["eligible"])) if row else (0, False)

    def category_event(self, db, category, email_id, version, event, reason):
        streak, _ = self.category_state(db, category)
        if event == "qualifying_send":
            streak += 1
        elif event == "reset":
            streak = 0
        eligible = streak >= AUTONOMOUS_THRESHOLD
        db.execute(
            "INSERT INTO category_stats VALUES (?, ?, ?) ON CONFLICT(category) "
            "DO UPDATE SET streak=excluded.streak, eligible=excluded.eligible",
            (category, streak, eligible),
        )
        db.execute(
            """INSERT INTO category_audit (category, email_id, version, event, reason, streak, eligible, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (category, email_id, version, event, reason, streak, eligible, now()),
        )

    def category_stats(self, autonomous_enabled):
        with self.connect() as db:
            states = {row["category"]: row for row in db.execute("SELECT * FROM category_stats")}
        return [{
            "category": category,
            "streak": states[category]["streak"] if category in states else 0,
            "eligible": bool(states[category]["eligible"]) if category in states else False,
            "threshold": AUTONOMOUS_THRESHOLD,
            "autonomous_enabled": autonomous_enabled,
        } for category in get_args(Category)]

    def category_audit(self, category, limit, offset):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM category_audit WHERE category=? ORDER BY id DESC LIMIT ? OFFSET ?",
                (category, limit, offset),
            )]
