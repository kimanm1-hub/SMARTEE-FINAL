"""
backup.py

Simple, dependency-free backup mechanism for smartee.db.

Until now smartee.db was a single file with zero protection: a bad edit,
a full disk, or an accidental delete would lose every request, booking,
session, and coaching note with no way back. This module doesn't require
any new infrastructure (no cloud, no cron mandatory) -- it just makes
"take a safe snapshot" a one-line call that the dashboard, the migration
script, and (optionally) a scheduled task can all use.

Uses sqlite3's own backup API (Connection.backup) rather than a raw file
copy, so a backup taken while the app is mid-write still produces a
consistent snapshot instead of a half-written file.
"""

import shutil
import os
import sqlite3
from datetime import datetime
from pathlib import Path

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))
BACKUP_DIR = Path(__file__).parent / "backups"

# Keep this many most-recent backups per reason before pruning older ones.
# Cheap insurance: smartee.db is small, and disk is cheap relative to the
# cost of losing real family/tutor data.
DEFAULT_KEEP = 30


def backup_now(reason: str = "manual") -> dict:
    """Takes a consistent snapshot of smartee.db into backups/, named with
    a timestamp and the reason it was taken (manual / daily / pre-migration
    / dashboard-open), then prunes old backups for that same reason so the
    folder doesn't grow forever. Returns a dict describing what happened --
    never raises, so a backup failure can never take down the app around
    it; the caller decides whether/how to surface the error."""
    if not DB_PATH.exists():
        error = f"No database found at {DB_PATH} -- nothing to back up yet."
        _record_job_run(status="error", detail=error)
        return {"error": error}

    BACKUP_DIR.mkdir(exist_ok=True)
    # Microsecond precision (not just seconds) so two backups taken in
    # rapid succession never collide on the same filename and silently
    # overwrite each other.
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_reason = "".join(c for c in reason if c.isalnum() or c in ("-", "_")) or "manual"
    dest = BACKUP_DIR / f"smartee_{safe_reason}_{timestamp}.db"

    try:
        # Deliberately NOT using db_utils.connect here (unlike every other
        # module) -- a backup file is meant to be a single, portable
        # snapshot someone can copy to a USB drive or cloud storage. If
        # dest_conn were opened in WAL mode, SQLite would create
        # accompanying -wal/-shm files next to it that a plain file copy
        # would miss, and the "one file = one complete backup" guarantee
        # this module exists for would quietly break.
        src_conn = sqlite3.connect(DB_PATH)
        dest_conn = sqlite3.connect(dest)
        with dest_conn:
            src_conn.backup(dest_conn)
        src_conn.close()
        dest_conn.close()
    except Exception as exc:  # noqa: BLE001 -- backups must never crash the caller
        error = f"Backup failed: {exc}"
        _record_job_run(status="error", detail=error)
        return {"error": error}

    removed = _prune_old_backups(reason=safe_reason, keep=DEFAULT_KEEP)
    _record_job_run(status="success", detail=f"reason={safe_reason}, {dest.stat().st_size} bytes")
    return {
        "status": "ok",
        "path": str(dest),
        "size_bytes": dest.stat().st_size,
        "pruned": removed,
    }


def _record_job_run(status: str, detail: str) -> None:
    """Best-effort -- job-health tracking must never be able to affect
    whether a real backup succeeds or fails."""
    try:
        import job_tracking
        job_tracking.record_job_run("backup", status=status, detail=detail)
    except Exception:  # noqa: BLE001
        pass


def _prune_old_backups(reason: str, keep: int) -> int:
    matching = sorted(
        BACKUP_DIR.glob(f"smartee_{reason}_*.db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    for stale in matching[keep:]:
        stale.unlink(missing_ok=True)
        removed += 1
    return removed


def list_backups() -> list:
    """Newest first, across all reasons -- what the dashboard shows."""
    if not BACKUP_DIR.exists():
        return []
    files = sorted(BACKUP_DIR.glob("smartee_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for f in files:
        out.append(
            {
                "filename": f.name,
                "path": str(f),
                "size_bytes": f.stat().st_size,
                "modified": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return out


def backed_up_today(reason: str = "dashboard-open") -> bool:
    """Used to avoid taking a redundant automatic backup every time the
    dashboard is simply reopened during the same day."""
    today = datetime.now().strftime("%Y%m%d")
    return any(f"smartee_{reason}_{today}" in p.name for p in BACKUP_DIR.glob(f"smartee_{reason}_*.db")) if BACKUP_DIR.exists() else False


def restore_from_backup(backup_path: str) -> dict:
    """Overwrites the live database with a chosen backup. This is
    deliberately NOT wired into any button in the dashboard -- restoring
    is rare, high-stakes, and should be a deliberate action taken with the
    app closed, not a click a coordinator can make by accident while
    looking at a list. Exposed here for a coordinator (or Matthew) to run
    by hand from a Python shell if a real restore is ever needed:
        python3 -c "import backup; print(backup.restore_from_backup('backups/smartee_manual_20260101_120000.db'))"
    Always takes a fresh safety backup of the CURRENT db first, so a
    restore is itself undoable."""
    src = Path(backup_path)
    if not src.exists():
        return {"error": f"Backup file not found: {backup_path}"}

    safety = backup_now(reason="pre-restore")
    if "error" in safety:
        return {"error": f"Refused to restore -- couldn't take a safety backup first: {safety['error']}"}

    try:
        shutil.copy2(src, DB_PATH)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"Restore failed: {exc}. Your previous database is safe at {safety['path']}."}

    return {"status": "restored", "from": str(src), "safety_backup": safety["path"]}
