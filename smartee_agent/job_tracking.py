"""
job_tracking.py

"Did the scheduled stuff actually run" visibility. Two things run on a
timer outside the interactive apps -- the daily database backup and the
weekly recruiting-gap digest -- and until now neither left any trace of
whether it had actually succeeded recently. If Task Scheduler silently
stopped firing, or the dashboard just wasn't opened for a while, nobody
would know until a backup turned out to be months stale or a gap digest
had quietly stopped arriving.

Deterministic, no LLM involved. One row per named job, overwritten with
its latest outcome -- this is "is it alive," not a full history log (the
jobs themselves are infrequent enough that a growing log isn't worth the
complexity here).
"""

import os
import sqlite3

import db_utils
from datetime import datetime
from pathlib import Path

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))

# How long since the last successful run before the dashboard should warn
# that a job looks stale. Backups are meant to happen daily; the gap
# digest weekly -- both get a little slack before flagging.
STALE_AFTER_HOURS = {
    "backup": 48,
    "weekly_gap_digest": 24 * 9,  # just over a week
}


def _connect():
    return db_utils.connect(DB_PATH)


def record_job_run(job_name: str, status: str = "success", detail: str = None) -> None:
    """Call this once at the end of a scheduled job's run -- success or
    failure. Best-effort: a failure to record a run should never itself
    raise, since that would be worse than just not having the record."""
    conn = _connect()
    try:
        conn.execute(
            """INSERT INTO scheduled_job_runs (job_name, last_run_at, status, detail)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(job_name) DO UPDATE SET last_run_at = excluded.last_run_at,
                   status = excluded.status, detail = excluded.detail""",
            (job_name, datetime.now().isoformat(timespec="seconds"), status, detail),
        )
        conn.commit()
    except Exception:  # noqa: BLE001
        pass
    finally:
        conn.close()


def get_job_status(job_name: str) -> dict:
    """Returns {"job_name", "last_run_at", "status", "detail", "stale"} or
    None if the job has never recorded a run at all (e.g. the scheduled
    task has never fired even once)."""
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM scheduled_job_runs WHERE job_name = ?", (job_name,)).fetchone()
        if not row:
            return None
        d = dict(row)
        last_run = datetime.fromisoformat(d["last_run_at"])
        hours_since = (datetime.now() - last_run).total_seconds() / 3600
        threshold = STALE_AFTER_HOURS.get(job_name, 48)
        d["hours_since_last_run"] = round(hours_since, 1)
        d["stale"] = hours_since > threshold
        return d
    finally:
        conn.close()


def all_job_statuses() -> list:
    """Every job that's ever recorded a run, newest-known-job first by
    name for a stable display order."""
    conn = _connect()
    try:
        names = [r["job_name"] for r in conn.execute("SELECT job_name FROM scheduled_job_runs ORDER BY job_name").fetchall()]
    finally:
        conn.close()
    return [get_job_status(name) for name in names]
