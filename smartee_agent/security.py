"""
security.py

A basic brute-force lockout for app logins gated by a shared secret
(the coordinator dashboard's password, and the tutor portal's access
codes). Before this, both could be guessed indefinitely -- no rate
limit, no delay, nothing. Low risk while this only runs on a single
trusted machine, but cheap to fix and worth doing before either ever
runs anywhere less controlled.

Deliberately simple: one global counter per scope (there's one
coordinator/password, and a small trusted group of tutors sharing one
login surface -- not enough of either to need per-identity tracking),
stored in the database so it survives a restart of the Streamlit app.
Two independent scopes ("dashboard" and "tutor_portal") so a run of
wrong attempts on one never locks out the other.
"""

import os
import sqlite3

import db_utils
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))

MAX_ATTEMPTS = 5
LOCKOUT_MINUTES = 5

# Each scope is backed by its own table (same shape), so a lockout on one
# login surface never affects the other. Table names come only from this
# fixed internal map, never from caller input, so building SQL with them
# directly is safe.
_SCOPE_TABLES = {
    "dashboard": "dashboard_login_attempts",
    "tutor_portal": "tutor_portal_login_attempts",
}


def _table_for(scope: str) -> str:
    if scope not in _SCOPE_TABLES:
        raise ValueError(f"Unknown security scope: {scope!r}")
    return _SCOPE_TABLES[scope]


def _connect():
    return db_utils.connect(DB_PATH)


def _ensure_row(conn, table: str):
    conn.execute(f"INSERT OR IGNORE INTO {table} (id, failed_count) VALUES (1, 0)")


def check_lockout(scope: str = "dashboard") -> dict:
    """Returns {"locked": bool, "seconds_remaining": int}. Call before
    showing/accepting a password or access-code attempt."""
    table = _table_for(scope)
    conn = _connect()
    try:
        _ensure_row(conn, table)
        conn.commit()
        row = conn.execute(f"SELECT * FROM {table} WHERE id = 1").fetchone()
        if row["locked_until"]:
            locked_until = datetime.fromisoformat(row["locked_until"])
            remaining = (locked_until - datetime.now()).total_seconds()
            if remaining > 0:
                return {"locked": True, "seconds_remaining": int(remaining)}
            # Lock has expired -- clear it so the next check is clean.
            conn.execute(f"UPDATE {table} SET locked_until = NULL, failed_count = 0 WHERE id = 1")
            conn.commit()
        return {"locked": False, "seconds_remaining": 0}
    finally:
        conn.close()


def record_failed_login(scope: str = "dashboard") -> dict:
    """Increments the failed-attempt count and locks out once it hits
    MAX_ATTEMPTS. Returns the same shape as check_lockout() plus
    attempts_remaining for a helpful message before lockout kicks in."""
    table = _table_for(scope)
    conn = _connect()
    try:
        _ensure_row(conn, table)
        conn.execute(f"UPDATE {table} SET failed_count = failed_count + 1 WHERE id = 1")
        row = conn.execute(f"SELECT failed_count FROM {table} WHERE id = 1").fetchone()
        failed_count = row["failed_count"]
        if failed_count >= MAX_ATTEMPTS:
            locked_until = datetime.now() + timedelta(minutes=LOCKOUT_MINUTES)
            conn.execute(
                f"UPDATE {table} SET locked_until = ? WHERE id = 1",
                (locked_until.isoformat(),),
            )
            conn.commit()
            return {"locked": True, "seconds_remaining": LOCKOUT_MINUTES * 60, "attempts_remaining": 0}
        conn.commit()
        return {"locked": False, "seconds_remaining": 0, "attempts_remaining": MAX_ATTEMPTS - failed_count}
    finally:
        conn.close()


def record_successful_login(scope: str = "dashboard") -> None:
    table = _table_for(scope)
    conn = _connect()
    try:
        _ensure_row(conn, table)
        conn.execute(f"UPDATE {table} SET failed_count = 0, locked_until = NULL WHERE id = 1")
        conn.commit()
    finally:
        conn.close()
