"""SQLite project, version, review and follow-up repositories."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3


class Missing(Exception):
    pass


class Conflict(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, transcript TEXT NOT NULL,
                    created_at TEXT NOT NULL, approved_version INTEGER
                );
                CREATE TABLE IF NOT EXISTS versions (
                    project_id INTEGER NOT NULL REFERENCES projects(id), version INTEGER NOT NULL,
                    transcript TEXT NOT NULL, plan TEXT NOT NULL, created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending', feedback TEXT, reviewed_at TEXT,
                    PRIMARY KEY (project_id, version)
                );
                CREATE TABLE IF NOT EXISTS comparisons (
                    id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, baseline_version INTEGER NOT NULL,
                    transcript TEXT NOT NULL, changes TEXT NOT NULL, created_at TEXT NOT NULL,
                    FOREIGN KEY (project_id, baseline_version) REFERENCES versions(project_id, version)
                );
            """)

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def one(db, sql, args):
        row = db.execute(sql, args).fetchone()
        if row is None:
            raise Missing
        return dict(row)

    @staticmethod
    def decode(row, field):
        result = dict(row)
        result[field] = json.loads(result[field])
        return result

    def create(self, body):
        with self.connection(write=True) as db:
            cursor = db.execute(
                "INSERT INTO projects (name, transcript, created_at) VALUES (?, ?, ?)",
                (body.name, body.transcript, now()),
            )
            return self.one(db, "SELECT * FROM projects WHERE id=?", (cursor.lastrowid,))

    def projects(self, limit, offset):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM projects ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
            )]

    def project(self, project_id):
        with self.connection() as db:
            return self.one(db, "SELECT * FROM projects WHERE id=?", (project_id,))

    def versions(self, project_id):
        with self.connection() as db:
            self.one(db, "SELECT id FROM projects WHERE id=?", (project_id,))
            return [self.decode(row, "plan") for row in db.execute(
                "SELECT * FROM versions WHERE project_id=? ORDER BY version DESC", (project_id,)
            )]

    def version(self, project_id, version):
        with self.connection() as db:
            return self.decode(self.one(db, "SELECT * FROM versions WHERE project_id=? AND version=?",
                                        (project_id, version)), "plan")

    def save_version(self, project_id, transcript, plan):
        with self.connection(write=True) as db:
            version = db.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 FROM versions WHERE project_id=?", (project_id,)
            ).fetchone()[0]
            db.execute(
                "INSERT INTO versions (project_id, version, transcript, plan, created_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, version, transcript, plan.model_dump_json(), now()),
            )
        return self.version(project_id, version)

    def review(self, project_id, version, review):
        with self.connection(write=True) as db:
            row = self.one(db, "SELECT * FROM versions WHERE project_id=? AND version=?", (project_id, version))
            latest = db.execute("SELECT MAX(version) FROM versions WHERE project_id=?", (project_id,)).fetchone()[0]
            if row["status"] != "pending" or version != latest:
                raise Conflict("Only the latest pending version can be reviewed")
            status = "approved" if review.action == "approve" else "rejected"
            db.execute("UPDATE versions SET status=?, feedback=?, reviewed_at=? WHERE project_id=? AND version=?",
                       (status, review.feedback, now(), project_id, version))
            if status == "approved":
                db.execute("UPDATE projects SET approved_version=? WHERE id=?", (version, project_id))
        return self.version(project_id, version)

    def save_comparison(self, project_id, baseline, transcript, changes):
        with self.connection(write=True) as db:
            project = self.one(db, "SELECT approved_version FROM projects WHERE id=?", (project_id,))
            if project["approved_version"] != baseline:
                raise Conflict("The approved baseline changed during comparison; retry")
            cursor = db.execute(
                "INSERT INTO comparisons (project_id, baseline_version, transcript, changes, created_at) "
                "VALUES (?, ?, ?, ?, ?)", (project_id, baseline, transcript,
                    json.dumps([change.model_dump() for change in changes]), now()),
            )
            return self.decode(self.one(db, "SELECT * FROM comparisons WHERE id=?", (cursor.lastrowid,)), "changes")

    def comparisons(self, project_id):
        with self.connection() as db:
            self.one(db, "SELECT id FROM projects WHERE id=?", (project_id,))
            return [self.decode(row, "changes") for row in db.execute(
                "SELECT * FROM comparisons WHERE project_id=? ORDER BY id DESC", (project_id,)
            )]
