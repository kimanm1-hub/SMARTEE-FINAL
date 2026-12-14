"""
Tests for backup.py -- taking, listing, and pruning database snapshots.
"""


def test_backup_now_creates_a_real_snapshot_file(backup_mod, db):
    result = backup_mod.backup_now(reason="test")
    assert result["status"] == "ok"
    from pathlib import Path
    assert Path(result["path"]).exists()
    assert result["size_bytes"] > 0


def test_backup_snapshot_contains_real_data(backup_mod, db):
    """Not just a copy of an empty file -- the snapshot should be a valid
    SQLite database with the same tutor roster."""
    import sqlite3
    result = backup_mod.backup_now(reason="test")

    orig_conn = sqlite3.connect(db)
    orig_count = orig_conn.execute("SELECT COUNT(*) FROM tutors").fetchone()[0]
    orig_conn.close()

    backup_conn = sqlite3.connect(result["path"])
    backup_count = backup_conn.execute("SELECT COUNT(*) FROM tutors").fetchone()[0]
    backup_conn.close()

    assert backup_count == orig_count
    assert backup_count > 0


def test_list_backups_returns_newest_first(backup_mod, db):
    import time
    backup_mod.backup_now(reason="first")
    time.sleep(0.05)  # filenames carry microsecond precision, but mtime resolution can be coarser on some filesystems
    backup_mod.backup_now(reason="second")

    listing = backup_mod.list_backups()
    assert len(listing) >= 2
    assert "second" in listing[0]["filename"]


def test_prune_keeps_only_the_configured_number(backup_mod, db, monkeypatch):
    monkeypatch.setattr(backup_mod, "DEFAULT_KEEP", 2)
    for _ in range(4):
        backup_mod.backup_now(reason="prunetest")

    remaining = [b for b in backup_mod.list_backups() if "prunetest" in b["filename"]]
    assert len(remaining) == 2


def test_backup_now_reports_error_for_missing_db(backup_mod, tmp_path, monkeypatch):
    monkeypatch.setattr(backup_mod, "DB_PATH", tmp_path / "does_not_exist.db")
    result = backup_mod.backup_now()
    assert "error" in result
