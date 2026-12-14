"""
Tests for job_tracking.py -- "did the scheduled jobs actually run"
visibility.
"""

from datetime import datetime, timedelta


def test_unknown_job_returns_none(job_tracking_mod, db):
    assert job_tracking_mod.get_job_status("something_never_run") is None


def test_record_and_read_back_a_run(job_tracking_mod, db):
    job_tracking_mod.record_job_run("backup", status="success", detail="12345 bytes")
    status = job_tracking_mod.get_job_status("backup")
    assert status["status"] == "success"
    assert status["detail"] == "12345 bytes"
    assert status["stale"] is False


def test_recording_again_overwrites_rather_than_duplicates(job_tracking_mod, db):
    job_tracking_mod.record_job_run("backup", status="success")
    job_tracking_mod.record_job_run("backup", status="error", detail="disk full")
    status = job_tracking_mod.get_job_status("backup")
    assert status["status"] == "error"
    assert status["detail"] == "disk full"


def test_stale_flag_true_when_last_run_too_long_ago(job_tracking_mod, db):
    import sqlite3
    old_timestamp = (datetime.now() - timedelta(hours=job_tracking_mod.STALE_AFTER_HOURS["backup"] + 1)).isoformat(timespec="seconds")
    conn = sqlite3.connect(job_tracking_mod.DB_PATH)
    conn.execute(
        "INSERT INTO scheduled_job_runs (job_name, last_run_at, status) VALUES ('backup', ?, 'success')",
        (old_timestamp,),
    )
    conn.commit()
    conn.close()

    status = job_tracking_mod.get_job_status("backup")
    assert status["stale"] is True


def test_all_job_statuses_lists_every_recorded_job(job_tracking_mod, db):
    job_tracking_mod.record_job_run("backup", status="success")
    job_tracking_mod.record_job_run("weekly_gap_digest", status="success")
    names = {j["job_name"] for j in job_tracking_mod.all_job_statuses()}
    assert names == {"backup", "weekly_gap_digest"}
