"""
db_utils.py

One shared place to open a connection to smartee.db, so every module gets
the same WAL-mode setup instead of each hand-rolling its own
sqlite3.connect() call.

Why this exists: smartee.db is shared by THREE separate, independently
running processes -- app.py (parent chat), coordinator_dashboard.py, and
tutor_portal.py -- each opening and closing its own short-lived
connections, potentially at the same moment (a parent submitting a
request while a coordinator confirms a booking while a tutor logs a
session). Under SQLite's default rollback-journal mode, any write takes
an exclusive lock on the WHOLE file for the duration of that write,
blocking every other connection -- even a read -- until it commits. Two
writes landing close enough together could exhaust Python's sqlite3
default 5-second lock-wait timeout and raise "database is locked",
surfacing as a raw crash (or, inside agent.py's tool-call path, a
confusing error shown verbatim to a parent) instead of anything graceful.

WAL (write-ahead logging) mode is the standard fix for exactly this
shape: once enabled, readers no longer block writers and writers no
longer block readers -- only writer-vs-writer contention remains, which
is rare here given how small and quick each write is. journal_mode is a
persistent property of the database FILE (set once, it stays WAL even
for connections that don't request it again), but every connection here
still asks for it explicitly -- cheap and a no-op once it's already set,
and it means a brand new database (fresh migrate_to_sqlite.py run) gets
WAL from its very first connection too.

busy_timeout is a second line of defense on top of WAL: if two writers
genuinely do contend, a connection waits up to this many milliseconds for
the lock instead of raising almost immediately.
"""

import sqlite3

BUSY_TIMEOUT_MS = 10_000


def connect(db_path, row_factory: bool = True) -> sqlite3.Connection:
    """Opens a WAL-mode connection to db_path. row_factory=True (the
    default, and what every caller here wants) makes rows accessible by
    column name (row["foo"]) instead of only by position."""
    conn = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    if row_factory:
        conn.row_factory = sqlite3.Row
    return conn
