"""
bookings.py

Tracks whether a proposed match actually became real, ongoing tutoring --
and measures tutor "stickiness" (repeat demand), which is the metric Josh
identified as the real signal of tutor quality, more so than the interview
process alone.

This is deliberately separate from agent.py: Smartee (the parent-facing AI)
has no way to know whether a family and tutor actually followed through --
that's real-world knowledge a coordinator has, not something the AI can
observe. So bookings are only ever created/updated by a human, through
coordinator_dashboard.py, never by the chat agent. Same "don't let the AI
assert things it can't know" principle that governs the rest of this
project, applied to a new kind of fact.

Deterministic, no LLM involved -- same principle as matching_engine.py and
emailer.py.
"""

import hmac
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import access_codes
import audit_log
import db_utils
import emailer

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))

VALID_STATUSES = ("Confirmed", "Active", "Completed", "Cancelled")


def _connect():
    return db_utils.connect(DB_PATH)


def _sync_tutor_capacity(conn, tutor_id: str, delta: int):
    """Keeps tutors.current_students / remaining_capacity in sync with real
    bookings. This is the fix for a real gap: booking confirmation used to
    never touch capacity at all, so Smartee would keep matching families to
    a tutor who was actually already full."""
    conn.execute(
        "UPDATE tutors SET current_students = MAX(0, current_students + ?) WHERE tutor_id = ?",
        (delta, tutor_id),
    )
    conn.execute(
        "UPDATE tutors SET remaining_capacity = MAX(0, max_students - current_students) WHERE tutor_id = ?",
        (tutor_id,),
    )


OCCUPYING_STATUSES = ("Confirmed", "Active")
FREEING_STATUSES = ("Completed", "Cancelled")


def top_recruitment_gaps(days: int = 30, limit: int = 10) -> list:
    """Same aggregation weekly_gap_digest.py emails -- surfaced directly in
    the dashboard too, since a coordinator shouldn't have to wait for a
    weekly email to see this."""
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT subject_needed, service_area, grade_level, format, COUNT(*) as request_count
            FROM recruitment_gaps
            WHERE created_at >= datetime('now', ?)
            GROUP BY subject_needed, service_area, grade_level, format
            ORDER BY request_count DESC
            LIMIT ?
            """,
            (f"-{days} days", limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def regenerate_tutor_access_code(tutor_id: str) -> dict:
    """For when a code has leaked or a tutor lost theirs. Old code stops
    working the moment this runs. The plaintext code is only ever returned
    here, at the moment it's generated -- it's stored hashed, so it can't
    be looked up again later, only reissued (which invalidates this one)."""
    conn = _connect()
    try:
        existing = conn.execute("SELECT tutor_id FROM tutors WHERE tutor_id = ?", (tutor_id,)).fetchone()
        if not existing:
            return {"error": f"No tutor found with ID {tutor_id}."}
        fresh = access_codes.generate_hashed_code()
        conn.execute(
            "UPDATE tutors SET access_code_hash = ?, access_code_salt = ? WHERE tutor_id = ?",
            (fresh["hash"], fresh["salt"], tutor_id),
        )
        conn.commit()
        audit_log.record("regenerate_access_code", tutor_id=tutor_id)
        return {"tutor_id": tutor_id, "access_code": fresh["code"]}
    finally:
        conn.close()


def create_booking(need_id: str, tutor_id: str, start_date: str = None, notes: str = None, notify_parent: bool = True) -> dict:
    """Call this once a coordinator has actually confirmed a match turned
    into a real, scheduled engagement. By default this also emails the
    parent a plain confirmation that a coordinator has matched them with a
    tutor -- before this, a parent only found out by coming back to
    Smartee and asking. A notification failure (e.g. email isn't
    configured) never blocks the booking itself -- it's reported back in
    the result's parent_notification field, not raised."""
    conn = _connect()
    try:
        need_row = conn.execute("SELECT * FROM client_needs WHERE need_id = ?", (need_id,)).fetchone()
        if not need_row:
            return {"error": f"No client need found with ID {need_id}."}
        existing = conn.execute(
            "SELECT booking_id, tutor_id, status FROM bookings WHERE need_id = ? AND status IN (?, ?)",
            (need_id, *OCCUPYING_STATUSES),
        ).fetchone()
        if existing:
            return {"error": f"{need_id} already has an active booking (#{existing['booking_id']} with {existing['tutor_id']}, status {existing['status']}). Cancel it first if this is a genuine change."}
        tutor = conn.execute("SELECT tutor_id, name, current_students, max_students FROM tutors WHERE tutor_id = ?", (tutor_id,)).fetchone()
        if not tutor:
            return {"error": f"No tutor found with ID {tutor_id}."}
        if tutor["current_students"] >= tutor["max_students"]:
            return {"error": f"{tutor_id} is already at capacity ({tutor['current_students']}/{tutor['max_students']}). Confirm anyway by raising their capacity first if this is intentional."}

        cur = conn.execute(
            "INSERT INTO bookings (need_id, tutor_id, status, start_date, notes) VALUES (?, ?, 'Confirmed', ?, ?)",
            (need_id, tutor_id, start_date, notes),
        )
        conn.execute("UPDATE client_needs SET status = 'Matched' WHERE need_id = ?", (need_id,))
        _sync_tutor_capacity(conn, tutor_id, +1)
        conn.commit()
        audit_log.record("create_booking", need_id=need_id, tutor_id=tutor_id, detail=f"booking_id={cur.lastrowid}, start_date={start_date}")

        result = {"booking_id": cur.lastrowid, "status": "created"}
        if notify_parent:
            try:
                result["parent_notification"] = emailer.send_parent_booking_confirmation(dict(need_row), tutor["name"])
            except Exception as exc:  # noqa: BLE001 -- a notification failure must never undo a real booking
                result["parent_notification"] = {"error": f"Failed to notify parent: {exc}"}
        return result
    finally:
        conn.close()


def pending_requests() -> list:
    """Requests Smartee has collected that don't have an active booking yet
    -- the actual 'waiting on a coordinator' queue, which nothing currently
    surfaces anywhere except by remembering details from an email. Excludes
    cancelled requests (a parent withdrawing is a real resolution, not
    something still waiting on anyone), and sorts by priority first so a
    High request doesn't get buried under a pile of Low ones."""
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT c.need_id, c.student_name, c.parent_name, c.subject_needed, c.grade_level,
                   c.service_area, c.format, c.session_location_type, c.priority, c.created_at AS need_created_at
            FROM client_needs c
            WHERE c.status != 'Cancelled'
              AND c.need_id NOT IN (
                SELECT need_id FROM bookings WHERE status IN (?, ?)
            )
            ORDER BY
                CASE c.priority WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 WHEN 'Low' THEN 2 ELSE 3 END,
                c.need_id DESC
            """,
            OCCUPYING_STATUSES,
        ).fetchall()
        pending = []
        for r in rows:
            d = dict(r)
            best = conn.execute(
                "SELECT tutor_id, fit_category FROM agent_matches WHERE need_id = ? "
                "ORDER BY CASE fit_category WHEN 'Strong Fit' THEN 0 WHEN 'Possible Fit' THEN 1 ELSE 2 END, rowid DESC LIMIT 1",
                (d["need_id"],),
            ).fetchone()
            if best:
                tutor_name = conn.execute("SELECT name FROM tutors WHERE tutor_id = ?", (best["tutor_id"],)).fetchone()
                d["best_match"] = f"{tutor_name['name']} ({best['fit_category']})" if tutor_name else None
            else:
                d["best_match"] = None
            pending.append(d)
        return pending
    finally:
        conn.close()


def stale_pending_requests(days: int = 30) -> list:
    """Pending requests (same definition as pending_requests()) that have
    been waiting an unusually long time. Without this, a dead lead from
    months ago looks identical in the queue to one from yesterday -- this
    is what lets a coordinator actually notice and follow up or close it
    out, instead of it just sitting there indefinitely."""
    cutoff = datetime.now() - timedelta(days=days)
    return [
        p for p in pending_requests()
        if p.get("need_created_at") and datetime.fromisoformat(p["need_created_at"]) < cutoff
    ]


def log_session(booking_id: int, session_date: str, logged_by: str = "coordinator", parent_paid: bool = False, tutor_paid: bool = False, notes: str = None) -> dict:
    """Record that one more session happened. This is the actual raw signal
    behind 'repeat demand' -- a family coming back for another session is
    the real vote of confidence, more informative than any interview.

    logged_by is the honesty safeguard for tutor self-reporting: every
    session's origin is recorded, never hidden, so a coordinator can filter
    to tutor-reported entries and spot-check them rather than trusting
    self-reported numbers blindly."""
    if logged_by not in ("coordinator", "tutor"):
        return {"error": "logged_by must be 'coordinator' or 'tutor'."}
    conn = _connect()
    try:
        existing = conn.execute("SELECT booking_id, status FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
        if not existing:
            return {"error": f"No booking found with ID {booking_id}."}

        conn.execute(
            """INSERT INTO sessions (booking_id, session_date, logged_by, parent_paid, tutor_paid, notes)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (booking_id, session_date, logged_by, int(parent_paid), int(tutor_paid), notes),
        )

        new_status = "Active" if existing["status"] == "Confirmed" else existing["status"]
        conn.execute(
            """UPDATE bookings
               SET sessions_completed = sessions_completed + 1,
                   last_session_date = ?,
                   status = ?,
                   updated_at = datetime('now')
               WHERE booking_id = ?""",
            (session_date, new_status, booking_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def flag_session_for_correction(session_id: int, note: str) -> dict:
    """A tutor's path to report a mistake in their own logged session --
    deliberately NOT a self-edit. The entry stays exactly as originally
    logged (preserving the paper trail's integrity) until a coordinator
    reviews the flag and decides what to do."""
    conn = _connect()
    try:
        existing = conn.execute("SELECT session_id FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if not existing:
            return {"error": f"No session found with ID {session_id}."}
        conn.execute(
            "UPDATE sessions SET flagged_for_correction = 1, flag_note = ? WHERE session_id = ?",
            (note, session_id),
        )
        conn.commit()
        return {"session_id": session_id, "status": "flagged"}
    finally:
        conn.close()


def resolve_session_flag(session_id: int) -> dict:
    """For a coordinator, once they've handled a flagged correction request."""
    conn = _connect()
    try:
        existing = conn.execute("SELECT session_id FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if not existing:
            return {"error": f"No session found with ID {session_id}."}
        conn.execute("UPDATE sessions SET flagged_for_correction = 0, flag_note = NULL WHERE session_id = ?", (session_id,))
        conn.commit()
        return {"session_id": session_id, "status": "resolved"}
    finally:
        conn.close()


def flagged_sessions_report() -> list:
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT s.*, t.name AS tutor_name, c.student_name
            FROM sessions s
            JOIN bookings b ON b.booking_id = s.booking_id
            JOIN tutors t ON t.tutor_id = b.tutor_id
            JOIN client_needs c ON c.need_id = b.need_id
            WHERE s.flagged_for_correction = 1
            ORDER BY s.session_date ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_sessions(booking_id: int) -> list:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM sessions WHERE booking_id = ? ORDER BY session_date DESC", (booking_id,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def update_session_payment(session_id: int, parent_paid: bool = None, tutor_paid: bool = None) -> dict:
    """For the coordinator to mark a session's payment status after the
    fact -- e.g. a tutor logs a session (honestly leaving parent_paid
    unset, since they can't attest to that), and once the parent actually
    pays, the coordinator marks it here."""
    conn = _connect()
    try:
        existing = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if not existing:
            return {"error": f"No session found with ID {session_id}."}
        new_parent_paid = int(parent_paid) if parent_paid is not None else existing["parent_paid"]
        new_tutor_paid = int(tutor_paid) if tutor_paid is not None else existing["tutor_paid"]
        conn.execute(
            "UPDATE sessions SET parent_paid = ?, tutor_paid = ? WHERE session_id = ?",
            (new_parent_paid, new_tutor_paid, session_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def unpaid_sessions_report() -> list:
    """Sessions where either side's payment hasn't been marked complete --
    a practical operational view, not just a retention metric: this is
    where unpaid invoices or un-paid-out tutors actually show up."""
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT s.session_id, s.session_date, s.logged_by, s.parent_paid, s.tutor_paid,
                   t.name AS tutor_name, c.student_name, c.parent_name
            FROM sessions s
            JOIN bookings b ON b.booking_id = s.booking_id
            JOIN tutors t ON t.tutor_id = b.tutor_id
            JOIN client_needs c ON c.need_id = b.need_id
            WHERE s.parent_paid = 0 OR s.tutor_paid = 0
            ORDER BY s.session_date ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def verify_tutor_access_code(access_code: str):
    """Returns the matching tutor's row if the code is valid, else None.
    This is the whole access-control boundary for the tutor portal -- a
    tutor can only ever see bookings for their own tutor_id, never anyone
    else's. Deliberately lightweight (a shared-secret code, not real
    password auth) -- fine for an internal tool with a small trusted group
    of tutors, not something to treat as production-grade security.

    Codes are stored hashed (with a per-tutor salt), so this can't just be
    a WHERE access_code = ? lookup -- it hashes the given code with each
    tutor's own salt and compares with a constant-time comparison
    (hmac.compare_digest), same principle as checking a real password."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM tutors WHERE access_code_hash IS NOT NULL").fetchall()
        for row in rows:
            candidate_hash = access_codes.hash_code(access_code, row["access_code_salt"])
            if hmac.compare_digest(candidate_hash, row["access_code_hash"]):
                return dict(row)
        return None
    finally:
        conn.close()


def bookings_for_tutor(tutor_id: str, status: str = None) -> list:
    conn = _connect()
    try:
        query = """
            SELECT b.*, c.student_name, c.subject_needed, c.preferred_days, c.preferred_times
            FROM bookings b
            JOIN client_needs c ON c.need_id = b.need_id
            WHERE b.tutor_id = ?
        """
        params = [tutor_id]
        if status:
            query += " AND b.status = ?"
            params.append(status)
        query += " ORDER BY b.created_at DESC"
        return [dict(r) for r in conn.execute(query, params).fetchall()]
    finally:
        conn.close()


TUTOR_EDITABLE_FIELDS = (
    "available_days", "available_times", "subjects", "format",
    "service_area", "max_drive_miles", "max_students", "status", "session_locations", "area_label", "subject_grade_limits",
)


def update_tutor(tutor_id: str, **fields) -> dict:
    """For a coordinator to update a tutor's live availability directly --
    e.g. 'Maya can't do Fridays anymore' -- without needing to edit the
    source workbook and re-run the full migration for a one-line change.
    Whitelisted the same way agent.py's update_client_need is: never build
    SQL from whatever keys happen to be passed."""
    fields = {k: v for k, v in fields.items() if v is not None}
    if not fields:
        return {"error": "No fields given to update."}
    unexpected = set(fields) - set(TUTOR_EDITABLE_FIELDS)
    if unexpected:
        return {"error": f"Cannot update unrecognized field(s): {sorted(unexpected)}."}

    conn = _connect()
    try:
        existing = conn.execute("SELECT tutor_id FROM tutors WHERE tutor_id = ?", (tutor_id,)).fetchone()
        if not existing:
            return {"error": f"No tutor found with ID {tutor_id}."}
        set_clause = ", ".join(f"{k} = ?" for k in fields)  # safe -- every k is whitelist-checked above
        conn.execute(f"UPDATE tutors SET {set_clause} WHERE tutor_id = ?", (*fields.values(), tutor_id))
        if "max_students" in fields:
            # capacity ceiling changed -- recompute remaining_capacity to match
            conn.execute(
                "UPDATE tutors SET remaining_capacity = MAX(0, max_students - current_students) WHERE tutor_id = ?",
                (tutor_id,),
            )
        conn.commit()
        audit_log.record("update_tutor", tutor_id=tutor_id, detail=f"fields changed: {sorted(fields.keys())}")
        row = conn.execute("SELECT * FROM tutors WHERE tutor_id = ?", (tutor_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def update_booking_status(booking_id: int, status: str, end_date: str = None, notes: str = None) -> dict:
    if status not in VALID_STATUSES:
        return {"error": f"Status must be one of {VALID_STATUSES}."}
    conn = _connect()
    try:
        existing = conn.execute("SELECT booking_id, tutor_id, status AS old_status FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
        if not existing:
            return {"error": f"No booking found with ID {booking_id}."}

        old_status = existing["old_status"]
        conn.execute(
            """UPDATE bookings
               SET status = ?, end_date = COALESCE(?, end_date), notes = COALESCE(?, notes),
                   updated_at = datetime('now')
               WHERE booking_id = ?""",
            (status, end_date, notes, booking_id),
        )

        # A booking occupies a capacity slot while Confirmed/Active, and
        # frees it once Completed/Cancelled -- adjust the tutor's live
        # capacity whenever a status change actually crosses that line,
        # in either direction (e.g. correcting a booking back to Active).
        if old_status in OCCUPYING_STATUSES and status in FREEING_STATUSES:
            _sync_tutor_capacity(conn, existing["tutor_id"], -1)
        elif old_status in FREEING_STATUSES and status in OCCUPYING_STATUSES:
            _sync_tutor_capacity(conn, existing["tutor_id"], +1)

        conn.commit()
        audit_log.record(
            "update_booking_status", need_id=None, tutor_id=existing["tutor_id"],
            detail=f"booking_id={booking_id}, {old_status} -> {status}",
        )
        row = conn.execute("SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def list_bookings(status: str = None) -> list:
    conn = _connect()
    try:
        query = """
            SELECT b.*, t.name AS tutor_name, c.student_name, c.subject_needed, c.parent_name
            FROM bookings b
            JOIN tutors t ON t.tutor_id = b.tutor_id
            JOIN client_needs c ON c.need_id = b.need_id
        """
        params = ()
        if status:
            query += " WHERE b.status = ?"
            params = (status,)
        query += " ORDER BY b.created_at DESC"
        return [dict(r) for r in conn.execute(query, params).fetchall()]
    finally:
        conn.close()


def cancel_need(need_id: str, actor: str = "coordinator") -> dict:
    """Shared by both agent.py's cancel_client_need tool and the coordinator
    dashboard, so the rule lives in exactly one place: refuses to cancel a
    request that already has a real active booking -- that's a coordinator's
    call to unwind, not something either surface should do silently.

    actor distinguishes who's really behind this in the audit log --
    agent.py passes "parent" when a parent asked Smartee to withdraw their
    own request; the dashboard leaves the "coordinator" default."""
    conn = _connect()
    try:
        need = conn.execute("SELECT need_id, status FROM client_needs WHERE need_id = ?", (need_id,)).fetchone()
        if not need:
            return {"error": f"No client need found with ID {need_id}."}
        if need["status"] == "Cancelled":
            return {"need_id": need_id, "status": "already cancelled"}
        active_booking = conn.execute(
            "SELECT booking_id, status FROM bookings WHERE need_id = ? AND status IN (?, ?)",
            (need_id, *OCCUPYING_STATUSES),
        ).fetchone()
        if active_booking:
            return {
                "error": (
                    f"This request already has an active booking (#{active_booking['booking_id']}, "
                    f"status {active_booking['status']}) -- cancel or complete that booking first "
                    "if you really want to withdraw the underlying request."
                )
            }
        conn.execute("UPDATE client_needs SET status = 'Cancelled' WHERE need_id = ?", (need_id,))
        conn.commit()
        audit_log.record("cancel_need", actor=actor, need_id=need_id)
        return {"need_id": need_id, "status": "cancelled"}
    finally:
        conn.close()


def update_need_priority(need_id: str, priority: str) -> dict:
    if priority not in ("High", "Medium", "Low"):
        return {"error": "Priority must be High, Medium, or Low."}
    conn = _connect()
    try:
        existing = conn.execute("SELECT need_id, priority FROM client_needs WHERE need_id = ?", (need_id,)).fetchone()
        if not existing:
            return {"error": f"No client need found with ID {need_id}."}
        conn.execute("UPDATE client_needs SET priority = ? WHERE need_id = ?", (priority, need_id))
        conn.commit()
        audit_log.record("update_need_priority", need_id=need_id, detail=f"{existing['priority']} -> {priority}")
        return {"need_id": need_id, "priority": priority}
    finally:
        conn.close()


def delete_client_need(need_id: str) -> dict:
    """A real, permanent deletion -- backs up the privacy commitment Smartee
    states to every parent ('used only for tutor-matching purposes'). This
    cascades through every table that references the need: sessions,
    bookings, match history, and recruitment-gap records, then the request
    itself. No undo -- the caller (coordinator_dashboard.py) is responsible
    for making sure this is a deliberate action, not a misclick."""
    conn = _connect()
    try:
        existing = conn.execute("SELECT need_id FROM client_needs WHERE need_id = ?", (need_id,)).fetchone()
        if not existing:
            return {"error": f"No client need found with ID {need_id}."}

        booking_ids = [r[0] for r in conn.execute("SELECT booking_id FROM bookings WHERE need_id = ?", (need_id,)).fetchall()]
        sessions_deleted = 0
        for bid in booking_ids:
            cur = conn.execute("DELETE FROM sessions WHERE booking_id = ?", (bid,))
            sessions_deleted += cur.rowcount
        bookings_deleted = conn.execute("DELETE FROM bookings WHERE need_id = ?", (need_id,)).rowcount
        matches_deleted = conn.execute("DELETE FROM agent_matches WHERE need_id = ?", (need_id,)).rowcount
        gaps_deleted = conn.execute("DELETE FROM recruitment_gaps WHERE need_id = ?", (need_id,)).rowcount
        conn.execute("DELETE FROM client_needs WHERE need_id = ?", (need_id,))
        conn.commit()
        audit_log.record(
            "delete_client_need", need_id=need_id,
            detail=f"sessions={sessions_deleted}, bookings={bookings_deleted}, matches={matches_deleted}, gaps={gaps_deleted}",
        )
        return {
            "need_id": need_id,
            "status": "deleted",
            "sessions_deleted": sessions_deleted,
            "bookings_deleted": bookings_deleted,
            "matches_deleted": matches_deleted,
            "gaps_deleted": gaps_deleted,
        }
    finally:
        conn.close()


def find_possible_duplicate_needs(phone_number: str = None, contact_email: str = None,
                                   student_name: str = None, subject_needed: str = None) -> list:
    """A parent could otherwise submit the same child's request twice (a
    retry after a slow reply, a second conversation weeks later, etc.)
    with no warning to either Smartee or a coordinator. This is a same-
    subject, same-child check: matches on contact (phone OR email) AND
    student name (case-insensitive) AND subject (case-insensitive), only
    against requests that aren't already Cancelled -- a cancelled request
    is a real prior resolution, not a live duplicate. Deliberately narrow
    (exact-ish match, not fuzzy) so it flags real repeats without crying
    wolf over a family with two different kids or two different subjects,
    which are both completely legitimate."""
    if not (phone_number or contact_email) or not student_name or not subject_needed:
        return []
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT need_id, student_name, subject_needed, status, created_at
            FROM client_needs
            WHERE status != 'Cancelled'
              AND lower(student_name) = lower(?)
              AND lower(subject_needed) = lower(?)
              AND (phone_number = ? OR contact_email = ?)
            ORDER BY created_at DESC
            """,
            (student_name, subject_needed, phone_number or "", contact_email or ""),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def request_data_deletion(need_id: str = None, phone_number: str = None, contact_email: str = None, note: str = None) -> dict:
    """The bridge for when a parent asks SMARTEE (in chat) to delete their
    data. Smartee has no delete access of its own -- by design, it can
    only ever read or (via cancel_need) withdraw a request, never destroy
    data -- so this creates a real, visible to-do for a coordinator
    instead, the same 'flag it for a human' pattern already used for
    session corrections and coaching notes. If need_id isn't given,
    resolves it from phone/email (there may be several -- the coordinator
    sees all of them tied to that contact info)."""
    if not need_id and not phone_number and not contact_email:
        return {"error": "Need either a need_id, phone number, or email to know whose data to flag for deletion."}
    conn = _connect()
    try:
        parent_name = None
        if need_id:
            row = conn.execute("SELECT parent_name, phone_number, contact_email FROM client_needs WHERE need_id = ?", (need_id,)).fetchone()
            if not row:
                return {"error": f"No client need found with ID {need_id}."}
            parent_name, phone_number, contact_email = row["parent_name"], row["phone_number"], row["contact_email"]
        else:
            row = conn.execute(
                "SELECT parent_name FROM client_needs WHERE phone_number = ? OR contact_email = ? ORDER BY created_at DESC LIMIT 1",
                (phone_number or "", contact_email or ""),
            ).fetchone()
            if row:
                parent_name = row["parent_name"]
        cur = conn.execute(
            """INSERT INTO deletion_requests (need_id, parent_name, phone_number, contact_email, note, status)
               VALUES (?, ?, ?, ?, ?, 'Open')""",
            (need_id, parent_name, phone_number, contact_email, note),
        )
        conn.commit()
        return {"request_id": cur.lastrowid, "status": "flagged for a coordinator to action"}
    finally:
        conn.close()


def open_deletion_requests() -> list:
    """Every unresolved deletion request -- surfaced as a dashboard banner,
    same pattern as flagged_sessions_report()/open_coaching_notes()."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM deletion_requests WHERE status = 'Open' ORDER BY requested_at ASC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def resolve_deletion_request(request_id: int, actually_deleted: bool = True) -> dict:
    """Marks a deletion request as handled. Doesn't itself delete anything
    -- a coordinator still uses the existing 'Privacy requests' tab
    (delete_client_need) to do the real deletion, then marks the request
    resolved here once that's done, or marks it resolved without deleting
    if it turns out not to apply (e.g. a duplicate flag, or the parent
    changed their mind)."""
    conn = _connect()
    try:
        existing = conn.execute("SELECT request_id FROM deletion_requests WHERE request_id = ?", (request_id,)).fetchone()
        if not existing:
            return {"error": f"No deletion request found with ID {request_id}."}
        conn.execute(
            "UPDATE deletion_requests SET status = 'Resolved', resolved_at = datetime('now') WHERE request_id = ?",
            (request_id,),
        )
        conn.commit()
        audit_log.record("resolve_deletion_request", detail=f"request_id={request_id}, actually_deleted={actually_deleted}")
        return {"request_id": request_id, "status": "resolved", "actually_deleted": actually_deleted}
    finally:
        conn.close()


def find_needs_by_contact(phone_number: str = None, contact_email: str = None) -> list:
    """For a returning parent asking 'what's the status of my request' --
    exact match only on phone or email, since that's effectively how the
    parent proves who they are here (same tier of proof as calling
    customer service and giving your number)."""
    if not phone_number and not contact_email:
        return []
    conn = _connect()
    try:
        if phone_number:
            rows = conn.execute(
                "SELECT * FROM client_needs WHERE phone_number = ? ORDER BY created_at DESC", (phone_number,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM client_needs WHERE contact_email = ? ORDER BY created_at DESC", (contact_email,)
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_booking_for_need(need_id: str):
    """The actual real-world status of a request -- whether a coordinator
    has confirmed a booking, and how it's going. Read-only: Smartee can
    check this, never create or change a booking itself."""
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT b.*, t.name AS tutor_name
            FROM bookings b JOIN tutors t ON t.tutor_id = b.tutor_id
            WHERE b.need_id = ?
            ORDER BY b.created_at DESC LIMIT 1
            """,
            (need_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def tutor_track_record(tutor_id: str, min_sessions_for_sticky: int = 4):
    """Single-tutor version of tutor_stickiness_report, for surfacing real
    retention data at the moment Smartee recommends someone -- e.g. 'families
    have averaged 6 sessions with her.' Returns None if there's no REAL
    session history yet (not just a booking with zero sessions logged) --
    a fresh booking with a 0.0 average would read as a bad signal to a
    parent when it actually just means 'too new to say anything yet'."""
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total_bookings,
                   ROUND(AVG(sessions_completed), 1) AS avg_sessions_per_booking,
                   SUM(sessions_completed) AS total_sessions,
                   SUM(CASE WHEN sessions_completed >= ? THEN 1 ELSE 0 END) AS sticky_bookings,
                   SUM(CASE WHEN status = 'Cancelled' THEN 1 ELSE 0 END) AS cancelled_bookings
            FROM bookings WHERE tutor_id = ?
            """,
            (min_sessions_for_sticky, tutor_id),
        ).fetchone()
        if not row or not row["total_sessions"]:
            return None
        d = dict(row)
        d["stickiness_rate"] = round(d["sticky_bookings"] / d["total_bookings"], 2)
        return d
    finally:
        conn.close()


def add_coaching_note(tutor_id: str, note: str) -> dict:
    """A real log of coaching conversations over time, not just a flag --
    this is the actual 'train' part of 'find, match, train, curate the
    right people.' A coordinator adds one after reviewing the stickiness
    report and deciding a tutor needs a conversation."""
    conn = _connect()
    try:
        existing = conn.execute("SELECT tutor_id FROM tutors WHERE tutor_id = ?", (tutor_id,)).fetchone()
        if not existing:
            return {"error": f"No tutor found with ID {tutor_id}."}
        cur = conn.execute("INSERT INTO coaching_notes (tutor_id, note) VALUES (?, ?)", (tutor_id, note))
        conn.commit()
        return {"note_id": cur.lastrowid, "status": "added"}
    finally:
        conn.close()


def resolve_coaching_note(note_id: int) -> dict:
    conn = _connect()
    try:
        existing = conn.execute("SELECT note_id FROM coaching_notes WHERE note_id = ?", (note_id,)).fetchone()
        if not existing:
            return {"error": f"No coaching note found with ID {note_id}."}
        conn.execute(
            "UPDATE coaching_notes SET resolved = 1, resolved_at = datetime('now') WHERE note_id = ?", (note_id,)
        )
        conn.commit()
        return {"note_id": note_id, "status": "resolved"}
    finally:
        conn.close()


def coaching_notes_for_tutor(tutor_id: str) -> list:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM coaching_notes WHERE tutor_id = ? ORDER BY created_at DESC", (tutor_id,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def open_coaching_notes() -> list:
    """Every unresolved coaching item across all tutors -- for a dashboard
    overview, same pattern as flagged_sessions_report()."""
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT cn.*, t.name AS tutor_name
            FROM coaching_notes cn JOIN tutors t ON t.tutor_id = cn.tutor_id
            WHERE cn.resolved = 0
            ORDER BY cn.created_at ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def tutor_stickiness_report(min_sessions_for_sticky: int = 4) -> list:
    """The actual metric Josh asked for: per-tutor repeat-demand stats,
    ranked by average sessions per engagement -- a tutor families keep
    coming back to is doing something right that an interview alone can't
    reveal. 'Sticky' here means an engagement reached at least
    min_sessions_for_sticky sessions, a simple proxy for 'this became a
    real ongoing relationship, not a one-off'."""
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT
                t.tutor_id,
                t.name AS tutor_name,
                COUNT(b.booking_id) AS total_bookings,
                SUM(CASE WHEN b.sessions_completed >= ? THEN 1 ELSE 0 END) AS sticky_bookings,
                SUM(CASE WHEN b.status = 'Cancelled' THEN 1 ELSE 0 END) AS cancelled_bookings,
                ROUND(AVG(b.sessions_completed), 1) AS avg_sessions_per_booking,
                SUM(b.sessions_completed) AS total_sessions_all_time
            FROM bookings b
            JOIN tutors t ON t.tutor_id = b.tutor_id
            GROUP BY t.tutor_id, t.name
            ORDER BY avg_sessions_per_booking DESC
            """,
            (min_sessions_for_sticky,),
        ).fetchall()
        report = []
        for r in rows:
            d = dict(r)
            d["stickiness_rate"] = round(d["sticky_bookings"] / d["total_bookings"], 2) if d["total_bookings"] else 0.0
            session_stats = conn.execute(
                """
                SELECT COUNT(*) AS n, SUM(s.tutor_paid) AS tutor_paid_count, SUM(s.logged_by = 'tutor') AS self_reported_count
                FROM sessions s JOIN bookings b ON b.booking_id = s.booking_id
                WHERE b.tutor_id = ?
                """,
                (d["tutor_id"],),
            ).fetchone()
            d["tutor_paid_rate"] = round(session_stats["tutor_paid_count"] / session_stats["n"], 2) if session_stats["n"] else None
            d["self_reported_sessions"] = session_stats["self_reported_count"] or 0
            report.append(d)
        return report
    finally:
        conn.close()
