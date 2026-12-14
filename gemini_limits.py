"""One local request clock shared by all Gemini clients on this account."""
from pathlib import Path
import sqlite3
import tempfile
import time


def throttle(request):
    # HTTPX invokes this for every physical attempt, including SDK retries.
    path = Path(tempfile.gettempdir()) / "ai-tech-gemini-clock.sqlite3"
    db = sqlite3.connect(path, timeout=30)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS clock (id INTEGER PRIMARY KEY, last REAL)")
            row = db.execute("SELECT last FROM clock WHERE id=1").fetchone()
            if row:
                delay = row[0] + 4.1 - time.monotonic()
                if 0 < delay <= 4.1:
                    time.sleep(delay)
            db.execute("INSERT OR REPLACE INTO clock VALUES (1, ?)", (time.monotonic(),))
    finally:
        db.close()


def http_options(timeout=30000):
    return {
        "timeout": timeout,
        "client_args": {"event_hooks": {"request": [throttle]}},
        "retry_options": {"attempts": 3, "initial_delay": 5, "exp_base": 2,
                          "max_delay": 12, "jitter": 1, "http_status_codes": [429]},
    }
