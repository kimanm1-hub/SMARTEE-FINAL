"""
audit_log.py

A real record of who/what changed real data, and when. Smartee's own
conversations are logged separately (conv_log.py) -- this is specifically
for state-changing actions in bookings.py: a booking created or its
status changed, a request cancelled or deleted, a priority changed, a
tutor's access code regenerated, a tutor's availability edited. With one
coordinator and no per-person login, this isn't about catching anyone --
it's about being able to answer "what happened to this request last
week" after the fact instead of relying on memory.

actor distinguishes a coordinator acting directly in the dashboard from
an action Smartee performed on a parent's explicit behalf (e.g. a
parent-initiated cancellation) -- both go through the same bookings.py
functions, so the actor is what tells them apart here.

Deterministic, no LLM involved. Best-effort: a failure to record an
audit entry must never block the real action it's describing.
"""

import os
import sqlite3

import db_utils
from pathlib import Path

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))


def _connect():
    return db_utils.connect(DB_PATH)


def record(action: str, actor: str = "coordinator", need_id: str = None, tutor_id: str = None, detail: str = None) -> None:
    try:
        conn = _connect()
        conn.execute(
            "INSERT INTO audit_log (actor, action, need_id, tutor_id, detail) VALUES (?, ?, ?, ?, ?)",
            (actor, action, need_id, tutor_id, detail),
        )
        conn.commit()
        conn.close()
    except Exception:  # noqa: BLE001 -- logging must never block the real action
        pass


def recent(limit: int = 200) -> list:
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY log_id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def for_need(need_id: str) -> list:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE need_id = ? ORDER BY log_id ASC", (need_id,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def for_tutor(tutor_id: str) -> list:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE tutor_id = ? ORDER BY log_id ASC", (tutor_id,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
