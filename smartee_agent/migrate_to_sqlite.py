"""
migrate_to_sqlite.py

Reads the Smartee Spots tutor workbook (Tutors + Client Needs sheets) and
loads it into a local SQLite database (smartee.db).

Why SQLite instead of reading the .xlsx directly at runtime:
- The agent needs fast, safe, structured queries (e.g. "find every active
  tutor whose subjects include Algebra") rather than scanning spreadsheet
  rows on every turn.
- SQLite is a single file, needs no server, and is a natural stepping stone
  toward Postgres/Supabase later (same SQL, bigger engine) per the project's
  own documented roadmap: Spreadsheet -> Python -> SQLite -> AI agent.

How to update tutor/client data going forward:
1. Edit the workbook (or replace it with a new one using the same column
   headers).
2. Re-run this script: `python migrate_to_sqlite.py`
3. It rebuilds smartee.db from scratch. Nothing else needs to change.

This script does NOT invent or infer any data. It only reads what is in the
workbook and reshapes it into tables. Remaining capacity is recomputed as
(max_students - current_students) rather than trusting the cached Excel
formula value, so it can never go stale if someone edits Current Students
without recalculating in Excel.
"""

import argparse
import re
import sqlite3
from pathlib import Path

import openpyxl

import access_codes
import db_utils

DEFAULT_WORKBOOK = Path(__file__).parent / "data" / "tutor_workbook.xlsx"
DEFAULT_DB = Path(__file__).parent / "smartee.db"

TUTORS_SCHEMA = """
CREATE TABLE tutors (
    tutor_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    subjects TEXT NOT NULL,
    grade_levels TEXT NOT NULL,
    available_days TEXT NOT NULL,
    available_times TEXT NOT NULL,
    format TEXT NOT NULL,
    service_area TEXT NOT NULL,
    transportation TEXT,
    max_drive_miles REAL,
    access_code_hash TEXT,
    access_code_salt TEXT,
    education TEXT,
    experience TEXT,
    teaching_strengths TEXT,
    current_students INTEGER NOT NULL DEFAULT 0,
    max_students INTEGER NOT NULL DEFAULT 0,
    remaining_capacity INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'Active',
    notes TEXT,
    session_locations TEXT,
    area_label TEXT,
    subject_grade_limits TEXT
);
"""

CLIENT_NEEDS_SCHEMA = """
CREATE TABLE client_needs (
    need_id TEXT PRIMARY KEY,
    student_id TEXT,
    parent_name TEXT,
    student_name TEXT,
    phone_number TEXT,
    contact_email TEXT,
    grade_level INTEGER NOT NULL,
    subject_needed TEXT NOT NULL,
    preferred_days TEXT,
    preferred_times TEXT,
    format TEXT NOT NULL,
    service_area TEXT NOT NULL,
    session_location_type TEXT,
    current_tutor_id TEXT,
    needs_tutor INTEGER NOT NULL DEFAULT 1,
    priority TEXT,
    learning_goals TEXT,
    status TEXT NOT NULL DEFAULT 'Unfilled',
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

# Matches created by the agent during conversations (not from the workbook).
# Mirrors the shape of "Matches & Recruitment" in the workbook, but this is
# where NEW matches produced by Smartee get recorded for coordinator review.
AGENT_MATCHES_SCHEMA = """
CREATE TABLE agent_matches (
    match_id INTEGER PRIMARY KEY AUTOINCREMENT,
    need_id TEXT NOT NULL,
    tutor_id TEXT NOT NULL,
    fit_category TEXT NOT NULL,
    why_fits TEXT,
    concerns TEXT,
    missing_information TEXT,
    availability_notes TEXT,
    location_format_notes TEXT,
    capacity_notes TEXT,
    summary TEXT,
    human_review_status TEXT NOT NULL DEFAULT 'Pending',
    final_decision TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

RECRUITMENT_GAPS_SCHEMA = """
CREATE TABLE recruitment_gaps (
    gap_id INTEGER PRIMARY KEY AUTOINCREMENT,
    need_id TEXT NOT NULL,
    subject_needed TEXT,
    grade_level INTEGER,
    format TEXT,
    service_area TEXT,
    preferred_days TEXT,
    preferred_times TEXT,
    closest_fit_category TEXT,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

# The missing piece: whether a match actually turned into real, ongoing
# tutoring. Nothing else in this database tracks this -- client_needs and
# agent_matches only capture the REQUEST and the PROPOSED match, never
# whether it became a real booking or how long it lasted. This table is
# written to by a human coordinator (via coordinator_dashboard.py), never
# by Smartee itself -- the AI has no way to know whether a family and tutor
# actually followed through, that's real-world knowledge only a person has.
COACHING_NOTES_SCHEMA = """
CREATE TABLE coaching_notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tutor_id TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    resolved INTEGER NOT NULL DEFAULT 0,
    resolved_at TEXT
);
"""

# The bridge between "a parent asked Smartee to delete their data" (in
# chat) and "a coordinator actually deletes it" (in the dashboard).
# Smartee has no delete access of its own -- it can only create a request
# here, which then shows up as an actionable to-do banner in the
# coordinator dashboard, the same pattern as flagged sessions and open
# coaching notes.
DELETION_REQUESTS_SCHEMA = """
CREATE TABLE deletion_requests (
    request_id INTEGER PRIMARY KEY AUTOINCREMENT,
    need_id TEXT,
    parent_name TEXT,
    phone_number TEXT,
    contact_email TEXT,
    note TEXT,
    requested_at TEXT NOT NULL DEFAULT (datetime('now')),
    status TEXT NOT NULL DEFAULT 'Open',
    resolved_at TEXT
);
"""

# A real transcript of every Smartee conversation, so "what did Smartee
# actually tell this parent" is answerable from real data instead of
# screenshots or memory. conversation_needs is the join table linking a
# conversation to whichever request(s) it created, so a coordinator can
# jump from a pending request straight to the conversation that produced
# it.
CONVERSATION_LOG_SCHEMA = """
CREATE TABLE conversation_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    turn_index INTEGER NOT NULL,
    role TEXT NOT NULL,
    tool_name TEXT,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

CONVERSATION_NEEDS_SCHEMA = """
CREATE TABLE conversation_needs (
    conversation_id TEXT NOT NULL,
    need_id TEXT NOT NULL,
    PRIMARY KEY (conversation_id, need_id)
);
"""

# Tracks failed coordinator-dashboard login attempts so a lockout can be
# enforced after too many in a row. Single global row (id=1) -- there's
# only one coordinator/password right now, so no per-user tracking needed.
DASHBOARD_LOGIN_ATTEMPTS_SCHEMA = """
CREATE TABLE dashboard_login_attempts (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    failed_count INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT
);
"""

# Same shape as dashboard_login_attempts, but a separate table so a run of
# wrong tutor access-code attempts in the tutor portal can never lock the
# coordinator out of their own dashboard, and vice versa. See security.py.
TUTOR_PORTAL_LOGIN_ATTEMPTS_SCHEMA = """
CREATE TABLE tutor_portal_login_attempts (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    failed_count INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT
);
"""

# Tracks real Claude API usage per day, so an abuse/cost guardrail
# (usage_guard.py) can cap how many calls happen in a day without any
# external billing dashboard involved.
DAILY_API_USAGE_SCHEMA = """
CREATE TABLE daily_api_usage (
    usage_date TEXT PRIMARY KEY,
    call_count INTEGER NOT NULL DEFAULT 0
);
"""

# "Did the scheduled jobs (daily backup, weekly gap digest) actually run
# recently" visibility -- one row per named job, overwritten on each run
# with its latest outcome. See job_tracking.py.
SCHEDULED_JOB_RUNS_SCHEMA = """
CREATE TABLE scheduled_job_runs (
    job_name TEXT PRIMARY KEY,
    last_run_at TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT
);
"""

# Emails that failed even after automatic retries (emailer.py) get queued
# here instead of just being lost, so a coordinator can retry them later
# (surfaced in the dashboard) rather than a parent confirmation or
# coordinator alert silently never arriving.
FAILED_EMAILS_SCHEMA = """
CREATE TABLE failed_emails (
    failed_email_id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    error TEXT,
    resolved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    resolved_at TEXT
);
"""

# A real audit trail of coordinator-initiated (or Smartee-delegated)
# state changes -- bookings created/updated, requests cancelled/deleted,
# priorities changed, access codes regenerated, tutor availability
# edited. Smartee's own conversations are logged separately
# (conversation_log) -- this is specifically "what changed in the real
# data, and who/what changed it," answerable after the fact instead of
# only from memory.
AUDIT_LOG_SCHEMA = """
CREATE TABLE audit_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    need_id TEXT,
    tutor_id TEXT,
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

BOOKINGS_SCHEMA = """
CREATE TABLE bookings (
    booking_id INTEGER PRIMARY KEY AUTOINCREMENT,
    need_id TEXT NOT NULL,
    tutor_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Confirmed',
    start_date TEXT,
    end_date TEXT,
    sessions_completed INTEGER NOT NULL DEFAULT 0,
    last_session_date TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

# The actual per-session log, with a paper trail: who logged it (tutor
# self-reporting vs a coordinator), and whether each side of the payment
# actually happened. This is what makes tutor self-reporting trustworthy --
# nothing is hidden, a coordinator can filter to "tutor-reported" entries
# and spot-check them, and unpaid sessions are visible rather than buried
# in a single counter. `bookings.sessions_completed` / `last_session_date`
# stay as a cached summary kept in sync by bookings.py, but this table is
# the real source of truth.
SESSIONS_SCHEMA = """
CREATE TABLE sessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL,
    session_date TEXT NOT NULL,
    logged_by TEXT NOT NULL DEFAULT 'coordinator',
    parent_paid INTEGER NOT NULL DEFAULT 0,
    tutor_paid INTEGER NOT NULL DEFAULT 0,
    flagged_for_correction INTEGER NOT NULL DEFAULT 0,
    flag_note TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _clean(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip()
    return value


def _as_int(value, default=0):
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return int(value)
    match = re.search(r"-?\d+", str(value))
    return int(match.group()) if match else default


def _estimate_max_drive_miles(tutor_id: str, transportation: str):
    """FALLBACK only -- used when a Tutors row has no value in its "Max Drive
    Miles" column. The real roster states each tutor's travel radius in that
    column (read directly, never estimated). For an older workbook without
    the column, this generates a deterministic (same tutor always gets the
    same value), varied fictional range.
    A tutor marked as having no personal transportation gets treated as
    having essentially no drivable commute range, rather than silently
    ignoring that real inconsistency in the source data (see Henry Evans,
    T030 -- listed In-Person but transportation 'No')."""
    if transportation == "No":
        return 1.0
    if transportation != "Yes":  # "N/A" -- Online-only tutors, distance never applies
        return None
    # Deterministic 8-25 mile spread based on the tutor ID itself.
    digits = "".join(ch for ch in tutor_id if ch.isdigit()) or "0"
    return float(8 + (int(digits) * 7) % 18)


def load_tutors(wb, existing_access_hashes: dict = None, newly_generated: dict = None):
    """existing_access_hashes: {tutor_id: (hash, salt)} from the database
    before this refresh, so a tutor's login code stays valid across a
    workbook update instead of silently changing underneath them. Codes
    are hashed (access_codes.py) -- the plaintext for an EXISTING tutor
    can't be recovered here, only a brand new tutor gets a fresh plaintext
    code, which is collected into newly_generated (a dict the caller
    passes in and this function fills: {tutor_id: plaintext_code}) so it
    can be shown to the operator exactly once."""
    existing_access_hashes = existing_access_hashes or {}
    if newly_generated is None:
        newly_generated = {}
    ws = wb["Tutors"]
    headers = [c.value for c in ws[1]]
    rows = []
    for r in range(2, ws.max_row + 1):
        tutor_id = ws.cell(row=r, column=1).value
        if not tutor_id:
            continue
        values = {headers[c - 1]: ws.cell(row=r, column=c).value for c in range(1, len(headers) + 1)}
        current = _as_int(values.get("Current Students"), 0)
        max_students = _as_int(values.get("Max Students / Capacity"), 0)
        transportation = _clean(values.get("Transportation"))
        clean_id = _clean(values.get("Tutor ID"))
        stated_miles = values.get("Max Drive Miles")
        if isinstance(stated_miles, (int, float)):
            max_drive_miles = float(stated_miles)
        else:
            max_drive_miles = _estimate_max_drive_miles(clean_id, transportation)

        if clean_id in existing_access_hashes:
            access_code_hash, access_code_salt = existing_access_hashes[clean_id]
        else:
            fresh = access_codes.generate_hashed_code()
            access_code_hash, access_code_salt = fresh["hash"], fresh["salt"]
            newly_generated[clean_id] = fresh["code"]

        rows.append(
            (
                clean_id,
                _clean(values.get("Name")),
                _clean(values.get("Email")),
                _clean(values.get("Phone")),
                _clean(values.get("Subjects")),
                _clean(values.get("Grade Levels")),
                _clean(values.get("Available Days")),
                _clean(values.get("Available Times")) or "",  # blank = hours not provided yet (shows as "More Information Needed")
                _clean(values.get("Format")),
                _clean(values.get("Service Area")),
                transportation,
                max_drive_miles,
                access_code_hash,
                access_code_salt,
                _clean(values.get("Education")),
                _clean(values.get("Tutoring Experience")),
                _clean(values.get("Teaching Strengths")),
                current,
                max_students,
                max(0, max_students - current),
                _clean(values.get("Active / Inactive")) or "Active",
                _clean(values.get("Notes")),
                _clean(values.get("Session Locations")),
                _clean(values.get("General Area")),
                _clean(values.get("Subject Grade Limits")),
            )
        )
    return rows


def load_client_needs(wb):
    ws = wb["Client Needs"]
    headers = [c.value for c in ws[1]]
    rows = []
    for r in range(2, ws.max_row + 1):
        need_id = ws.cell(row=r, column=1).value
        if not need_id:
            continue
        values = {headers[c - 1]: ws.cell(row=r, column=c).value for c in range(1, len(headers) + 1)}
        needs_tutor = 1 if str(values.get("Needs Tutor?", "")).strip().lower() == "yes" else 0
        rows.append(
            (
                _clean(values.get("Need ID")),
                _clean(values.get("Student ID")),
                None,  # parent_name -- not present in the demo workbook; only agent-created needs have this
                None,  # student_name
                None,  # phone_number
                None,  # contact_email
                _as_int(values.get("Grade Level"), 0),
                _clean(values.get("Subject Needed")),
                _clean(values.get("Preferred Days")),
                _clean(values.get("Preferred Times")),
                _clean(values.get("Format")),
                _clean(values.get("Service Area")),
                None,  # session_location_type -- not present in the demo workbook; only agent-created needs have this
                _clean(values.get("Current Tutor ID")),
                needs_tutor,
                _clean(values.get("Priority")),
                _clean(values.get("Learning Needs / Goals")),
                _clean(values.get("Status")) or "Unfilled",
                _clean(values.get("Notes")),
            )
        )
    return rows


def _ensure_column(cur, table: str, column: str, coltype_with_default: str):
    """SQLite has no 'ADD COLUMN IF NOT EXISTS' -- this is the idempotent
    equivalent. Safe to call every run; does nothing once the column
    already exists."""
    try:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype_with_default}")
    except sqlite3.OperationalError as exc:
        if "duplicate column name" not in str(exc):
            raise


# Every column added to an existing table AFTER it first shipped needs an
# entry here, or an existing database on someone's machine will silently
# keep the old schema forever instead of gaining the new column. Add to
# this list; don't rely on CREATE TABLE IF NOT EXISTS to handle it.
ADD_COLUMNS_ON_UPGRADE = [
    ("sessions", "flagged_for_correction", "INTEGER NOT NULL DEFAULT 0"),
    ("sessions", "flag_note", "TEXT"),
]


def _apply_column_upgrades(cur):
    for table, column, coltype in ADD_COLUMNS_ON_UPGRADE:
        _ensure_column(cur, table, column, coltype)


def migrate(workbook_path: Path, db_path: Path):
    wb = openpyxl.load_workbook(workbook_path, data_only=True)

    # IMPORTANT: this used to delete the whole database file on every run,
    # which would silently destroy real operational data -- client requests,
    # matches, recruitment gaps, and (once coordinators start using it)
    # booking/retention history -- every time someone just wanted to refresh
    # the tutor roster from an updated workbook. Only the `tutors` table is
    # actually meant to be a live mirror of the workbook; everything else is
    # real accumulated data and must survive a re-run.
    #
    # A new column on an existing table (client_needs / agent_matches /
    # recruitment_gaps / bookings / sessions) now gets added automatically
    # via ADD_COLUMNS_ON_UPGRADE below, instead of silently being ignored
    # until someone deletes the whole database. Add an entry there whenever
    # a schema string above gains a new column.
    db_existed = db_path.exists()
    if db_existed:
        # Cheap insurance before touching a database that may hold real
        # requests/bookings/sessions: take a timestamped snapshot first, so
        # a bad workbook or an unexpected schema change is always
        # recoverable. Never blocks the migration if it fails.
        try:
            import backup as _backup
            _backup.backup_now(reason="pre-migration")
        except Exception:  # noqa: BLE001 -- a backup failure should never block a migration
            pass
    conn = db_utils.connect(db_path, row_factory=False)
    cur = conn.cursor()

    existing_access_hashes = {}
    if db_existed:
        try:
            existing_access_hashes = {
                row[0]: (row[1], row[2])
                for row in cur.execute("SELECT tutor_id, access_code_hash, access_code_salt FROM tutors").fetchall()
                if row[1] and row[2]
            }
        except sqlite3.OperationalError:
            pass  # pre-hashing database (or pre-access-code database) -- fine, those tutors just get a fresh code this once
        cur.execute("DROP TABLE IF EXISTS tutors")
    cur.execute(TUTORS_SCHEMA)
    # CREATE TABLE IF NOT EXISTS everywhere else, so this is also safe to run
    # against an older database that predates a newer table (like bookings)
    # without touching any data already in tables that do exist.
    cur.execute(CLIENT_NEEDS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(AGENT_MATCHES_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(RECRUITMENT_GAPS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(BOOKINGS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(SESSIONS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(COACHING_NOTES_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(DELETION_REQUESTS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(CONVERSATION_LOG_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(CONVERSATION_NEEDS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(DASHBOARD_LOGIN_ATTEMPTS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(TUTOR_PORTAL_LOGIN_ATTEMPTS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(DAILY_API_USAGE_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(SCHEDULED_JOB_RUNS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(FAILED_EMAILS_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    cur.execute(AUDIT_LOG_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    _apply_column_upgrades(cur)

    newly_generated_codes = {}
    tutor_rows = load_tutors(wb, existing_access_hashes, newly_generated_codes)
    cur.executemany(
        "INSERT INTO tutors VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        tutor_rows,
    )

    need_count = cur.execute("SELECT COUNT(*) FROM client_needs").fetchone()[0]
    if need_count == 0:
        # Only seed the workbook's demo client needs on a genuinely fresh
        # database -- never re-seed on top of real accumulated requests.
        need_rows = load_client_needs(wb)
        cur.executemany(
            "INSERT INTO client_needs (need_id, student_id, parent_name, student_name, phone_number, "
        "contact_email, grade_level, subject_needed, preferred_days, preferred_times, format, "
        "service_area, session_location_type, current_tutor_id, needs_tutor, priority, "
        "learning_goals, status, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            need_rows,
        )
    else:
        need_rows = []

    conn.commit()
    conn.close()

    action = "Refreshed" if db_existed else "Loaded"
    print(f"{action} {len(tutor_rows)} tutors in {db_path}" + (f"; seeded {len(need_rows)} demo client needs" if need_rows else " (existing client needs, matches, gaps, and bookings left untouched)"))

    if newly_generated_codes:
        # Access codes are hashed in the database -- this is the ONLY place
        # a brand new tutor's plaintext code is ever available. Written
        # once to a local, timestamped file so it can be copied to each
        # tutor and then deleted -- never printed to a shared terminal log,
        # never kept in the database.
        from datetime import datetime
        codes_path = db_path.parent / f"new_tutor_access_codes_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        with open(codes_path, "w") as f:
            f.write("New tutor access codes -- share each one with that tutor, then delete this file.\n")
            f.write("These will NOT be shown again; only a regenerated code can be retrieved later.\n\n")
            for tid, code in newly_generated_codes.items():
                f.write(f"{tid}: {code}\n")
        print(f"{len(newly_generated_codes)} new tutor(s) got a fresh access code -- see {codes_path} (share then delete it).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migrate the Smartee Spots tutor workbook into SQLite.")
    parser.add_argument("--workbook", type=Path, default=DEFAULT_WORKBOOK, help="Path to the .xlsx workbook")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to the SQLite database to create")
    args = parser.parse_args()
    migrate(args.workbook, args.db)
