"""
conftest.py

Shared pytest fixtures. The core trick: every module that touches the
database (bookings, agent, backup, conv_log, security) reads its DB_PATH
from the SMARTEE_DB_PATH environment variable if set, falling back to the
real smartee.db otherwise. The `db` fixture below builds a fresh, real
SQLite database (via migrate_to_sqlite.migrate -- the same function that
builds the production database, so tests exercise the real schema and
seeding logic too) in a temp directory, points every module at it, and
reloads those modules so their module-level DB_PATH picks up the new
path. Each test function gets its own throwaway database -- nothing here
ever touches the real smartee.db.
"""

import importlib
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import migrate_to_sqlite  # noqa: E402

DB_TOUCHING_MODULES = [
    "bookings", "agent", "backup", "conv_log", "security", "usage_guard",
    "job_tracking", "weekly_gap_digest", "audit_log", "emailer",
]


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Builds a fresh real database (real schema, real 30-tutor roster from
    the actual workbook, real demo client_needs) in an isolated temp
    directory, then points bookings/agent/backup/conv_log/security at it."""
    db_path = tmp_path / "smartee_test.db"
    migrate_to_sqlite.migrate(migrate_to_sqlite.DEFAULT_WORKBOOK, db_path)

    monkeypatch.setenv("SMARTEE_DB_PATH", str(db_path))
    for mod_name in DB_TOUCHING_MODULES:
        if mod_name in sys.modules:
            importlib.reload(sys.modules[mod_name])
        else:
            importlib.import_module(mod_name)

    yield db_path

    # Reload again after the test so a later test/fixture that imports
    # these modules fresh doesn't accidentally see a stale DB_PATH from a
    # monkeypatched env var that's about to be torn down.
    for mod_name in DB_TOUCHING_MODULES:
        if mod_name in sys.modules:
            importlib.reload(sys.modules[mod_name])


@pytest.fixture
def bookings_mod(db):
    import bookings
    return bookings


@pytest.fixture
def agent_mod(db):
    import agent
    return agent


@pytest.fixture
def conv_log_mod(db):
    import conv_log
    return conv_log


@pytest.fixture
def security_mod(db):
    import security
    return security


@pytest.fixture
def backup_mod(db, monkeypatch, tmp_path):
    import backup
    # backup.py's BACKUP_DIR is relative to the module file, not the env
    # var -- redirect it into the test's own tmp_path so backup tests
    # never touch the real project's backups/ folder.
    monkeypatch.setattr(backup, "BACKUP_DIR", tmp_path / "backups")
    return backup


@pytest.fixture
def usage_guard_mod(db):
    import usage_guard
    return usage_guard


@pytest.fixture
def job_tracking_mod(db):
    import job_tracking
    return job_tracking


@pytest.fixture
def audit_log_mod(db):
    import audit_log
    return audit_log


@pytest.fixture
def emailer_mod(db, monkeypatch):
    import emailer
    # Never let a test actually try to reach a real SMTP server.
    monkeypatch.setattr(emailer, "RETRY_DELAY_SECONDS", 0)
    return emailer
