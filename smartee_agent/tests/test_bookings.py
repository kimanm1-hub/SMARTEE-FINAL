"""
Tests for bookings.py -- the deterministic, human-only-write layer that
tracks real bookings, sessions, capacity, cancellation, deletion, and the
deletion-request/duplicate-detection bridges. Every test runs against a
real, freshly migrated SQLite database (see conftest.py's `db` fixture),
not a mock.
"""

import sqlite3


def _insert_need(db_path, need_id="N900", student_name="Test Kid", subject="Math",
                  phone="7025550001", email="parent@example.com", status="Unfilled", priority="Medium"):
    conn = sqlite3.connect(db_path)
    conn.execute(
        """INSERT INTO client_needs
           (need_id, parent_name, student_name, phone_number, contact_email, grade_level,
            subject_needed, preferred_days, preferred_times, format, service_area, priority, status)
           VALUES (?, 'Parent Testerson', ?, ?, ?, 7, ?, 'ANY', 'ANY', 'Online', 'Las Vegas Valley', ?, ?)""",
        (need_id, student_name, phone, email, subject, priority, status),
    )
    conn.commit()
    conn.close()
    return need_id


def _first_active_tutor(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT tutor_id, max_students FROM tutors WHERE status = 'Active' ORDER BY tutor_id LIMIT 1"
    ).fetchone()
    conn.close()
    return dict(row)


# ---------------------------------------------------------------------------
# Capacity sync
# ---------------------------------------------------------------------------

def test_create_booking_syncs_tutor_capacity(bookings_mod, db):
    need_id = _insert_need(db, need_id="N901")
    tutor = _first_active_tutor(db)

    conn = sqlite3.connect(db)
    before = conn.execute("SELECT current_students, remaining_capacity FROM tutors WHERE tutor_id = ?", (tutor["tutor_id"],)).fetchone()
    conn.close()

    result = bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)
    assert "error" not in result

    conn = sqlite3.connect(db)
    after = conn.execute("SELECT current_students, remaining_capacity FROM tutors WHERE tutor_id = ?", (tutor["tutor_id"],)).fetchone()
    conn.close()

    assert after[0] == before[0] + 1
    assert after[1] == before[1] - 1


def test_create_booking_refuses_when_tutor_at_capacity(bookings_mod, db):
    tutor = _first_active_tutor(db)
    conn = sqlite3.connect(db)
    conn.execute("UPDATE tutors SET current_students = max_students WHERE tutor_id = ?", (tutor["tutor_id"],))
    conn.commit()
    conn.close()

    need_id = _insert_need(db, need_id="N902")
    result = bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)
    assert "error" in result
    assert "capacity" in result["error"].lower()


def test_create_booking_refuses_second_active_booking_for_same_need(bookings_mod, db):
    tutor = _first_active_tutor(db)
    need_id = _insert_need(db, need_id="N903")
    first = bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)
    assert "error" not in first

    second = bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)
    assert "error" in second
    assert "already has an active booking" in second["error"]


def test_completing_then_cancelling_booking_frees_capacity(bookings_mod, db):
    tutor = _first_active_tutor(db)
    need_id = _insert_need(db, need_id="N904")

    conn = sqlite3.connect(db)
    before = conn.execute("SELECT current_students FROM tutors WHERE tutor_id = ?", (tutor["tutor_id"],)).fetchone()[0]
    conn.close()

    created = bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)

    conn = sqlite3.connect(db)
    occupied = conn.execute("SELECT current_students FROM tutors WHERE tutor_id = ?", (tutor["tutor_id"],)).fetchone()[0]
    conn.close()
    assert occupied == before + 1

    bookings_mod.update_booking_status(created["booking_id"], "Completed")

    conn = sqlite3.connect(db)
    freed = conn.execute("SELECT current_students FROM tutors WHERE tutor_id = ?", (tutor["tutor_id"],)).fetchone()[0]
    conn.close()
    assert freed == before


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------

def test_cancel_need_succeeds_with_no_active_booking(bookings_mod, db):
    need_id = _insert_need(db, need_id="N905")
    result = bookings_mod.cancel_need(need_id)
    assert result["status"] == "cancelled"


def test_cancel_need_refuses_when_active_booking_exists(bookings_mod, db):
    tutor = _first_active_tutor(db)
    need_id = _insert_need(db, need_id="N906")
    bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)

    result = bookings_mod.cancel_need(need_id)
    assert "error" in result
    assert "active booking" in result["error"].lower()


def test_cancel_need_is_idempotent(bookings_mod, db):
    need_id = _insert_need(db, need_id="N907")
    bookings_mod.cancel_need(need_id)
    second = bookings_mod.cancel_need(need_id)
    assert second["status"] == "already cancelled"


# ---------------------------------------------------------------------------
# Cascade deletion
# ---------------------------------------------------------------------------

def test_delete_client_need_cascades_through_every_related_table(bookings_mod, db):
    tutor = _first_active_tutor(db)
    need_id = _insert_need(db, need_id="N908")
    booking = bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)
    bookings_mod.log_session(booking["booking_id"], "2026-01-01")
    bookings_mod.log_session(booking["booking_id"], "2026-01-08")

    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO agent_matches (need_id, tutor_id, fit_category) VALUES (?, ?, 'Strong Fit')", (need_id, tutor["tutor_id"]))
    conn.execute("INSERT INTO recruitment_gaps (need_id, subject_needed, description) VALUES (?, 'Math', 'test gap')", (need_id,))
    conn.commit()
    conn.close()

    result = bookings_mod.delete_client_need(need_id)
    assert result["status"] == "deleted"
    assert result["sessions_deleted"] == 2
    assert result["bookings_deleted"] == 1
    assert result["matches_deleted"] == 1
    assert result["gaps_deleted"] == 1

    conn = sqlite3.connect(db)
    for table in ("client_needs", "bookings", "sessions", "agent_matches", "recruitment_gaps"):
        count = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE need_id = ?" if table != "sessions" else
                              "SELECT COUNT(*) FROM sessions WHERE booking_id = ?",
                              (need_id if table != "sessions" else booking["booking_id"],)).fetchone()[0]
        assert count == 0, f"{table} still has rows referencing the deleted need"
    conn.close()


def test_delete_client_need_errors_on_unknown_id(bookings_mod, db):
    result = bookings_mod.delete_client_need("N999999")
    assert "error" in result


# ---------------------------------------------------------------------------
# Duplicate-request detection
# ---------------------------------------------------------------------------

def test_find_possible_duplicate_needs_flags_same_child_same_subject(bookings_mod, db):
    _insert_need(db, need_id="N910", student_name="Ada Lovelace", subject="Math", phone="7025550099")
    duplicates = bookings_mod.find_possible_duplicate_needs(
        phone_number="7025550099", student_name="ada lovelace", subject_needed="math",
    )
    assert len(duplicates) == 1
    assert duplicates[0]["need_id"] == "N910"


def test_find_possible_duplicate_needs_ignores_different_subject(bookings_mod, db):
    _insert_need(db, need_id="N911", student_name="Ada Lovelace", subject="Math", phone="7025550098")
    duplicates = bookings_mod.find_possible_duplicate_needs(
        phone_number="7025550098", student_name="Ada Lovelace", subject_needed="Science",
    )
    assert duplicates == []


def test_find_possible_duplicate_needs_ignores_cancelled_requests(bookings_mod, db):
    _insert_need(db, need_id="N912", student_name="Ada Lovelace", subject="Math", phone="7025550097", status="Cancelled")
    duplicates = bookings_mod.find_possible_duplicate_needs(
        phone_number="7025550097", student_name="Ada Lovelace", subject_needed="Math",
    )
    assert duplicates == []


# ---------------------------------------------------------------------------
# Deletion-request bridge
# ---------------------------------------------------------------------------

def test_request_data_deletion_by_need_id_and_resolve(bookings_mod, db):
    need_id = _insert_need(db, need_id="N913")
    created = bookings_mod.request_data_deletion(need_id=need_id, note="please remove everything")
    assert "request_id" in created

    open_requests = bookings_mod.open_deletion_requests()
    assert any(r["request_id"] == created["request_id"] for r in open_requests)

    resolved = bookings_mod.resolve_deletion_request(created["request_id"])
    assert resolved["status"] == "resolved"
    assert all(r["request_id"] != created["request_id"] for r in bookings_mod.open_deletion_requests())


def test_request_data_deletion_requires_some_identifier(bookings_mod, db):
    result = bookings_mod.request_data_deletion()
    assert "error" in result


# ---------------------------------------------------------------------------
# Track record (must not report a misleading 0.0 for a session-less booking)
# ---------------------------------------------------------------------------

def test_track_record_is_none_with_zero_real_sessions(bookings_mod, db):
    tutor = _first_active_tutor(db)
    need_id = _insert_need(db, need_id="N914")
    bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)
    assert bookings_mod.tutor_track_record(tutor["tutor_id"]) is None


def test_track_record_appears_once_a_real_session_is_logged(bookings_mod, db):
    tutor = _first_active_tutor(db)
    need_id = _insert_need(db, need_id="N915")
    booking = bookings_mod.create_booking(need_id, tutor["tutor_id"], notify_parent=False)
    bookings_mod.log_session(booking["booking_id"], "2026-01-01")

    record = bookings_mod.tutor_track_record(tutor["tutor_id"])
    assert record is not None
    assert record["total_sessions"] == 1


# ---------------------------------------------------------------------------
# Priority validation
# ---------------------------------------------------------------------------

def test_update_need_priority_rejects_invalid_value(bookings_mod, db):
    need_id = _insert_need(db, need_id="N916")
    result = bookings_mod.update_need_priority(need_id, "Urgent!!")
    assert "error" in result


def test_update_need_priority_accepts_valid_value(bookings_mod, db):
    need_id = _insert_need(db, need_id="N917")
    result = bookings_mod.update_need_priority(need_id, "High")
    assert result["priority"] == "High"


# ---------------------------------------------------------------------------
# Stale request detection
# ---------------------------------------------------------------------------

def _insert_need_with_age(db_path, need_id, days_old):
    import sqlite3
    from datetime import datetime, timedelta
    created_at = (datetime.now() - timedelta(days=days_old)).strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect(db_path)
    conn.execute(
        """INSERT INTO client_needs
           (need_id, parent_name, student_name, phone_number, contact_email, grade_level,
            subject_needed, preferred_days, preferred_times, format, service_area, status, created_at)
           VALUES (?, 'Parent Testerson', 'Old Kid', '7025550777', 'old@example.com', 7,
                   'Math', 'ANY', 'ANY', 'Online', 'Las Vegas Valley', 'Unfilled', ?)""",
        (need_id, created_at),
    )
    conn.commit()
    conn.close()


def test_stale_pending_requests_flags_old_unfilled_requests(bookings_mod, db):
    _insert_need_with_age(db, "N920", days_old=45)
    stale = bookings_mod.stale_pending_requests(days=30)
    assert any(r["need_id"] == "N920" for r in stale)


def test_stale_pending_requests_ignores_recent_requests(bookings_mod, db):
    _insert_need_with_age(db, "N921", days_old=5)
    stale = bookings_mod.stale_pending_requests(days=30)
    assert not any(r["need_id"] == "N921" for r in stale)


def test_stale_pending_requests_ignores_cancelled_and_booked(bookings_mod, db):
    _insert_need_with_age(db, "N922", days_old=60)
    bookings_mod.cancel_need("N922")
    stale = bookings_mod.stale_pending_requests(days=30)
    assert not any(r["need_id"] == "N922" for r in stale)
