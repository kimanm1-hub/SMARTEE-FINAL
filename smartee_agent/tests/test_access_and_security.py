"""
Tests for access_codes.py (hashed tutor login codes), bookings.py's
access-code verification/regeneration, and security.py's dashboard-login
lockout.
"""

import sqlite3

import pytest

import access_codes


# ---------------------------------------------------------------------------
# access_codes.py -- pure hashing logic, no database
# ---------------------------------------------------------------------------

def test_hash_code_is_deterministic_for_same_code_and_salt():
    salt = access_codes.generate_salt()
    assert access_codes.hash_code("ABC123", salt) == access_codes.hash_code("abc123", salt)  # case-insensitive, per normalization


def test_hash_code_differs_across_salts():
    code = "ABC123"
    salt_a, salt_b = access_codes.generate_salt(), access_codes.generate_salt()
    assert access_codes.hash_code(code, salt_a) != access_codes.hash_code(code, salt_b)


def test_generate_hashed_code_round_trips():
    fresh = access_codes.generate_hashed_code()
    assert access_codes.hash_code(fresh["code"], fresh["salt"]) == fresh["hash"]


# ---------------------------------------------------------------------------
# bookings.py -- real DB-backed verification
# ---------------------------------------------------------------------------

def test_tutors_have_no_plaintext_access_code_column_populated(bookings_mod, db):
    """After migration, every tutor should have a hash+salt, and the old
    plaintext access_code column should no longer even exist."""
    conn = sqlite3.connect(db)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(tutors)").fetchall()}
    assert "access_code" not in columns
    assert "access_code_hash" in columns
    assert "access_code_salt" in columns

    row = conn.execute("SELECT access_code_hash, access_code_salt FROM tutors LIMIT 1").fetchone()
    conn.close()
    assert row[0] and row[1]


def test_regenerate_access_code_then_verify_succeeds(bookings_mod, db):
    conn = sqlite3.connect(db)
    tutor_id = conn.execute("SELECT tutor_id FROM tutors LIMIT 1").fetchone()[0]
    conn.close()

    result = bookings_mod.regenerate_tutor_access_code(tutor_id)
    assert "access_code" in result

    verified = bookings_mod.verify_tutor_access_code(result["access_code"])
    assert verified is not None
    assert verified["tutor_id"] == tutor_id


def test_old_access_code_stops_working_after_regeneration(bookings_mod, db):
    conn = sqlite3.connect(db)
    tutor_id = conn.execute("SELECT tutor_id FROM tutors LIMIT 1").fetchone()[0]
    conn.close()

    first = bookings_mod.regenerate_tutor_access_code(tutor_id)
    bookings_mod.regenerate_tutor_access_code(tutor_id)  # issue a second one

    assert bookings_mod.verify_tutor_access_code(first["access_code"]) is None


def test_verify_garbage_code_returns_none(bookings_mod, db):
    assert bookings_mod.verify_tutor_access_code("NOTAREALCODE") is None


# ---------------------------------------------------------------------------
# security.py -- dashboard login lockout
# ---------------------------------------------------------------------------

def test_not_locked_out_initially(security_mod, db):
    result = security_mod.check_lockout()
    assert result["locked"] is False


def test_locks_out_after_max_attempts(security_mod, db):
    for _ in range(security_mod.MAX_ATTEMPTS - 1):
        result = security_mod.record_failed_login()
        assert result["locked"] is False

    final = security_mod.record_failed_login()
    assert final["locked"] is True

    status = security_mod.check_lockout()
    assert status["locked"] is True
    assert status["seconds_remaining"] > 0


def test_successful_login_resets_failed_count(security_mod, db):
    security_mod.record_failed_login()
    security_mod.record_failed_login()
    security_mod.record_successful_login()

    # Should now take MAX_ATTEMPTS fresh failures to lock out again, not
    # just one more on top of the earlier two.
    for _ in range(security_mod.MAX_ATTEMPTS - 1):
        result = security_mod.record_failed_login()
        assert result["locked"] is False


# ---------------------------------------------------------------------------
# security.py -- tutor-portal scope, and independence from the dashboard scope
# ---------------------------------------------------------------------------

def test_unknown_scope_raises(security_mod, db):
    with pytest.raises(ValueError):
        security_mod.check_lockout(scope="not-a-real-scope")


def test_tutor_portal_scope_not_locked_out_initially(security_mod, db):
    result = security_mod.check_lockout(scope="tutor_portal")
    assert result["locked"] is False


def test_tutor_portal_scope_locks_out_after_max_attempts(security_mod, db):
    for _ in range(security_mod.MAX_ATTEMPTS - 1):
        result = security_mod.record_failed_login(scope="tutor_portal")
        assert result["locked"] is False

    final = security_mod.record_failed_login(scope="tutor_portal")
    assert final["locked"] is True

    status = security_mod.check_lockout(scope="tutor_portal")
    assert status["locked"] is True


def test_scopes_are_independent(security_mod, db):
    """The whole point of separate tables: too many wrong tutor access
    codes must never lock the coordinator out of their own dashboard, and
    vice versa."""
    # Lock out the tutor_portal scope.
    for _ in range(security_mod.MAX_ATTEMPTS):
        security_mod.record_failed_login(scope="tutor_portal")
    assert security_mod.check_lockout(scope="tutor_portal")["locked"] is True

    # The dashboard scope must be completely unaffected.
    assert security_mod.check_lockout(scope="dashboard")["locked"] is False
    assert security_mod.check_lockout()["locked"] is False  # default scope == "dashboard"

    # And the reverse: locking out the dashboard scope doesn't touch tutor_portal
    # (tutor_portal is already locked here, so just confirm dashboard locking
    # doesn't raise or interfere with it).
    for _ in range(security_mod.MAX_ATTEMPTS):
        security_mod.record_failed_login(scope="dashboard")
    assert security_mod.check_lockout(scope="dashboard")["locked"] is True
    assert security_mod.check_lockout(scope="tutor_portal")["locked"] is True
