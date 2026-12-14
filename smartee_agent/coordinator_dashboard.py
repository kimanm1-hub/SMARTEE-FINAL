"""
coordinator_dashboard.py

A SEPARATE app from app.py (the parent-facing Smartee chat). This is for a
human coordinator to record what actually happened after a match was
proposed -- did it become a real booking, how many sessions has it had,
is it still going. Smartee never touches this data itself; it has no way
to know whether a family and tutor actually followed through in the real
world.

This is also where "real success is repeat demand" (per Josh) actually
becomes visible: the stickiness report ranks tutors by how many sessions
families keep coming back for, which is a much stronger signal than
anything an interview alone can surface.

ACCESS: optionally gated behind COORDINATOR_DASHBOARD_PASSWORD (an
environment variable, same pattern as ANTHROPIC_API_KEY /
SMTP_APP_PASSWORD). This holds every parent's contact info, all booking
and payment records, and the ability to regenerate a tutor's access
code, so for any real use it should sit behind a password -- but with
nothing to protect from anyone outside the room (a local demo, your own
machine, no one else on the network), leaving the variable unset skips
the login screen entirely and opens straight to the dashboard. Set the
variable at any point to turn the login screen back on. Deliberately a
single shared password when it IS set, not a real per-person login
system -- fine for one coordinator using this locally; once this moves
to Supabase, real per-person auth and Row Level Security should replace
this entirely, same caveat as the tutor portal's access codes.

Run with:
    streamlit run coordinator_dashboard.py
"""

import os
import sqlite3

import streamlit as st

import audit_log
import backup
import bookings
import conv_log
import db_utils
import emailer
import job_tracking
import security
import theme

st.set_page_config(page_title="Smartee Spots -- Coordinator Dashboard", page_icon="📋", layout="wide")
theme.inject_custom_css()

DASHBOARD_PASSWORD = os.environ.get("COORDINATOR_DASHBOARD_PASSWORD")

if "coordinator_authenticated" not in st.session_state:
    # With no password configured, there's nothing to log in TO -- treat
    # the dashboard as already "authenticated" and skip the screen
    # entirely, rather than demanding a password just to demand one.
    st.session_state.coordinator_authenticated = not DASHBOARD_PASSWORD

if DASHBOARD_PASSWORD and not st.session_state.coordinator_authenticated:
    theme.branded_header("Coordinator Dashboard", "Sign in to continue", emoji="📋")
    lockout = security.check_lockout()
    if lockout["locked"]:
        minutes, seconds = divmod(lockout["seconds_remaining"], 60)
        st.error(
            f"Too many incorrect attempts -- locked for another {minutes}m {seconds}s. "
            "This resets automatically once the lockout expires."
        )
        st.stop()

    entered = st.text_input("Password", type="password")
    if st.button("Log in", type="primary"):
        if entered == DASHBOARD_PASSWORD:
            security.record_successful_login()
            st.session_state.coordinator_authenticated = True
            st.rerun()
        else:
            result = security.record_failed_login()
            if result["locked"]:
                st.error(f"Too many incorrect attempts -- locked for {security.LOCKOUT_MINUTES} minutes.")
            else:
                st.error(f"Incorrect password. {result['attempts_remaining']} attempt(s) left before a temporary lockout.")
    st.stop()

theme.branded_header("Coordinator Dashboard", "Real bookings, tutor stickiness, and everything Smartee can't see", emoji="📋")
st.caption("Tracks real bookings and tutor stickiness. Smartee (the parent-facing chat) never writes to this data -- only a coordinator does.")
if DASHBOARD_PASSWORD:
    # Nothing to log out OF when there's no password configured -- the
    # dashboard is just always open in that case.
    if st.button("Log out"):
        st.session_state.coordinator_authenticated = False
        st.rerun()

_backup_status_before_auto_backup = job_tracking.get_job_status("backup")
if not backup.backed_up_today():
    backup.backup_now(reason="dashboard-open")

flagged = bookings.flagged_sessions_report()
if flagged:
    with st.expander(f"🚩 {len(flagged)} session(s) flagged for correction by a tutor", expanded=True):
        for s in flagged:
            st.write(f"**{s['tutor_name']}** + {s['student_name']}, {s['session_date']}: \"{s['flag_note']}\"")
            if st.button("Mark resolved", key=f"resolve_{s['session_id']}"):
                bookings.resolve_session_flag(s["session_id"])
                st.rerun()

open_coaching = bookings.open_coaching_notes()
if open_coaching:
    with st.expander(f"🎯 {len(open_coaching)} open coaching item(s)", expanded=False):
        for n in open_coaching:
            st.write(f"**{n['tutor_name']}** ({n['created_at']}): {n['note']}")
            if st.button("Mark resolved", key=f"coach_resolve_{n['note_id']}"):
                bookings.resolve_coaching_note(n["note_id"])
                st.rerun()

open_deletions = bookings.open_deletion_requests()
if open_deletions:
    with st.expander(f"🗑️ {len(open_deletions)} data deletion request(s) from Smartee", expanded=True):
        st.caption("A parent asked Smartee (in chat) to delete their data. Handle it in the Privacy "
                   "requests tab, then mark it resolved here.")
        for d in open_deletions:
            label = d["parent_name"] or d["phone_number"] or d["contact_email"] or "unknown contact"
            need_part = f", need {d['need_id']}" if d["need_id"] else " (no specific need_id given -- look up by contact info)"
            st.write(f"**{label}**{need_part} -- requested {d['requested_at']}" + (f": \"{d['note']}\"" if d["note"] else ""))
            if st.button("Mark resolved", key=f"deletion_resolve_{d['request_id']}"):
                bookings.resolve_deletion_request(d["request_id"])
                st.rerun()

#  Use the backup job's status from BEFORE this page load's own
# auto-backup ran -- otherwise opening the dashboard after backups had
# silently stopped for days would immediately mask the problem by taking
# one right then and showing "ran just now," defeating the whole point of
# this check.
_current_job_statuses = [
    _backup_status_before_auto_backup if j and j["job_name"] == "backup" else j
    for j in job_tracking.all_job_statuses()
]
stale_jobs = [j for j in _current_job_statuses if j and j["stale"]]
# Only "backup" belongs in a never-run check: it auto-runs from inside
# this very dashboard (see backup.backed_up_today() above), so a backup
# that's STILL never run by the time this line executes means something
# is actually wrong. weekly_gap_digest has no in-app trigger at all -- it
# only ever runs via an external Task Scheduler job, which is entirely
# optional (see README) and plenty of setups, including a local-only one,
# will never configure it on purpose. Flagging "never run" for an
# optional feature nobody turned on isn't a health problem, it's just
# noise -- it still gets a STALE warning below if it ran before and then
# stopped, which is the actual signal worth surfacing.
never_run_jobs = [name for name in ("backup",) if job_tracking.get_job_status(name) is None]
if stale_jobs or never_run_jobs:
    with st.expander("⏰ Scheduled job health check", expanded=True):
        for j in stale_jobs:
            st.warning(
                f"**{j['job_name']}** last ran {j['hours_since_last_run']} hours ago (status: {j['status']}) -- "
                f"that's longer than expected. Check that Task Scheduler (or the dashboard, for backups) is "
                f"still actually running this."
            )
        for name in never_run_jobs:
            st.info(f"**{name}** has never recorded a run yet -- if you expect it to run on a schedule, double check that schedule is actually set up.")

failed_emails = emailer.unresolved_failed_emails()
if failed_emails:
    with st.expander(f"✉️ {len(failed_emails)} email(s) failed to send and need retrying", expanded=True):
        st.caption(
            "Each of these already went through automatic retries and still failed -- usually a "
            "transient network/SMTP hiccup. Nothing else was lost: the underlying booking or request "
            "is already saved. Retry below once things look back to normal."
        )
        for fe in failed_emails:
            st.write(f"**To:** {fe['recipient']} -- **Subject:** {fe['subject']} -- queued {fe['created_at']}")
            st.caption(f"Last error: {fe['error']}")
        if st.button("Retry all failed emails"):
            result = emailer.retry_failed_emails()
            if "error" in result:
                st.error(result["error"])
            else:
                st.success(f"Sent {result['sent']}, still failing: {result['still_failing']}.")
            st.rerun()

stale_requests = bookings.stale_pending_requests(days=30)
if stale_requests:
    with st.expander(f"🕰️ {len(stale_requests)} request(s) pending 30+ days", expanded=False):
        st.caption(
            "These have been sitting unresolved for a while and look identical to a fresh request in "
            "the normal queue -- probably worth a quick follow-up, or withdrawing if the family's gone quiet."
        )
        for r in stale_requests:
            st.write(f"**{r['need_id']}** -- {r['student_name']} ({r['subject_needed']}), requested {r['need_created_at']}")
            if st.button("Withdraw this request", key=f"stale_withdraw_{r['need_id']}"):
                bookings.cancel_need(r["need_id"])
                st.rerun()

tab_new, tab_manage, tab_tutors, tab_gaps, tab_unpaid, tab_privacy, tab_report, tab_backups, tab_transcripts, tab_audit = st.tabs(
    ["Log a new booking", "Manage existing bookings", "Manage tutor availability", "Recruitment gaps", "Unpaid sessions", "Privacy requests", "Tutor stickiness report", "Backups", "Transcripts", "Audit log"]
)


def _connect():
    return db_utils.connect(bookings.DB_PATH)


with tab_new:
    st.subheader("Requests waiting on a coordinator")
    st.caption("Sorted High priority first.")
    pending = bookings.pending_requests()
    if not pending:
        st.success("Nothing pending -- every request either has an active booking, was cancelled, or hasn't been created yet.")
    else:
        st.dataframe(
            pending,
            column_order=["need_id", "priority", "student_name", "parent_name", "subject_needed", "grade_level", "service_area", "format", "session_location_type", "best_match", "need_created_at"],
            column_config={
                "need_id": "Need ID", "priority": "Priority", "student_name": "Student", "parent_name": "Parent",
                "subject_needed": "Subject", "grade_level": "Grade", "service_area": "Area",
                "format": "Format", "session_location_type": "Home/Library", "best_match": "Smartee's top match", "need_created_at": "Requested",
            },
            use_container_width=True, hide_index=True,
        )

        with st.expander("Change a request's priority or withdraw it"):
            pending_labels = {f"{p['need_id']} -- {p['student_name']} ({p['subject_needed']}, currently {p['priority']})": p for p in pending}
            chosen_pending_label = st.selectbox("Which request?", list(pending_labels.keys()), key="priority_target")
            chosen_pending = pending_labels[chosen_pending_label]
            col_p, col_c = st.columns(2)
            with col_p:
                new_priority = st.selectbox("Set priority", ["High", "Medium", "Low"], key="new_priority_select")
                if st.button("Update priority"):
                    result = bookings.update_need_priority(chosen_pending["need_id"], new_priority)
                    if "error" in result:
                        st.error(result["error"])
                    else:
                        st.success(f"Priority set to {new_priority}.")
                        st.rerun()
            with col_c:
                st.write("")
                st.write("")
                if st.button("Withdraw this request", help="Marks it cancelled -- the family no longer needs it."):
                    result = bookings.cancel_need(chosen_pending["need_id"])
                    if "error" in result:
                        st.error(result["error"])
                    else:
                        st.success("Request withdrawn.")
                        st.rerun()

    st.divider()
    st.subheader("Confirm a match became a real booking")
    conn = _connect()
    tutors = conn.execute("SELECT tutor_id, name FROM tutors WHERE status = 'Active' ORDER BY name").fetchall()
    conn.close()

    if not pending or not tutors:
        st.info("Nothing pending to book right now." if tutors else "No active tutors found -- run migrate_to_sqlite.py first.")
    else:
        need_labels = {
            f"{n['need_id']} -- {n['student_name']} ({n['subject_needed']}), parent: {n['parent_name']}" + (f" -- Smartee suggested: {n['best_match']}" if n["best_match"] else ""): n["need_id"]
            for n in pending
        }
        tutor_labels = {f"{t['name']} ({t['tutor_id']})": t["tutor_id"] for t in tutors}

        chosen_need_label = st.selectbox("Which request? (only requests without an active booking are shown)", list(need_labels.keys()))
        chosen_tutor_label = st.selectbox("Which tutor did they go with?", list(tutor_labels.keys()))
        start_date = st.date_input("Start date")
        notes = st.text_area("Notes (optional)")

        if st.button("Confirm booking", type="primary"):
            result = bookings.create_booking(
                need_id=need_labels[chosen_need_label],
                tutor_id=tutor_labels[chosen_tutor_label],
                start_date=str(start_date),
                notes=notes or None,
            )
            if "error" in result:
                st.error(result["error"])
            else:
                msg = f"Booking #{result['booking_id']} created."
                notification = result.get("parent_notification") or {}
                if notification.get("status") == "sent":
                    msg += " Parent notified by email."
                elif "error" in notification:
                    msg += f" (Parent notification not sent: {notification['error']})"
                st.success(msg)
                st.rerun()

with tab_manage:
    st.subheader("Update an existing booking")
    col_status, col_search = st.columns([1, 2])
    with col_status:
        status_filter = st.selectbox("Show", ["All", "Confirmed", "Active", "Completed", "Cancelled"])
    with col_search:
        search_text = st.text_input("Search by student or tutor name", "")
    rows = bookings.list_bookings(status=None if status_filter == "All" else status_filter)
    if search_text.strip():
        needle = search_text.strip().lower()
        rows = [r for r in rows if needle in (r["student_name"] or "").lower() or needle in (r["tutor_name"] or "").lower()]

    if not rows:
        st.info("No bookings match that filter yet.")
    else:
        for row in rows:
            with st.expander(
                f"#{row['booking_id']} -- {row['tutor_name']} + {row['student_name']} ({row['subject_needed']}) -- {row['status']}, {row['sessions_completed']} session(s)"
            ):
                col1, col2, col3 = st.columns(3)
                with col1:
                    session_date = st.date_input("Log a session on", key=f"date_{row['booking_id']}")
                    parent_paid = st.checkbox("Parent paid", key=f"pp_{row['booking_id']}")
                    tutor_paid = st.checkbox("Tutor paid", key=f"tp_{row['booking_id']}")
                    if st.button("Log session", key=f"log_{row['booking_id']}"):
                        bookings.log_session(
                            row["booking_id"], str(session_date), logged_by="coordinator",
                            parent_paid=parent_paid, tutor_paid=tutor_paid,
                        )
                        st.rerun()
                with col2:
                    new_status = st.selectbox(
                        "Change status", bookings.VALID_STATUSES,
                        index=bookings.VALID_STATUSES.index(row["status"]),
                        key=f"status_{row['booking_id']}",
                    )
                    if st.button("Update status", key=f"upd_{row['booking_id']}"):
                        bookings.update_booking_status(row["booking_id"], new_status)
                        st.rerun()
                with col3:
                    st.write(f"Parent: {row['parent_name']}")
                    st.write(f"Started: {row.get('start_date') or '?'}")
                    st.write(f"Last session: {row.get('last_session_date') or '?'}")
                if row.get("notes"):
                    st.caption(f"Notes: {row['notes']}")

                session_log = bookings.list_sessions(row["booking_id"])
                if session_log:
                    st.caption("Session history (who logged each one):")
                    for s in session_log:
                        origin = "🎓 tutor-reported" if s["logged_by"] == "tutor" else "📋 coordinator-logged"
                        paid_bits = []
                        paid_bits.append("parent paid" if s["parent_paid"] else "parent NOT paid")
                        paid_bits.append("tutor paid" if s["tutor_paid"] else "tutor NOT paid")
                        note_bit = f" -- \"{s['notes']}\"" if s.get("notes") else ""
                        st.text(f"  {s['session_date']} -- {origin} -- {', '.join(paid_bits)}{note_bit}")

with tab_tutors:
    st.subheader("All tutors at a glance")
    conn = _connect()
    all_tutors = conn.execute("SELECT * FROM tutors ORDER BY name").fetchall()
    conn.close()

    st.dataframe(
        [dict(t) for t in all_tutors],
        column_order=["name", "tutor_id", "status", "current_students", "max_students", "subjects", "area_label", "available_days"],
        column_config={
            "name": "Name", "tutor_id": "ID", "status": "Status",
            "current_students": "Current", "max_students": "Max",
            "subjects": "Subjects", "area_label": "General area", "available_days": "Days",
        },
        use_container_width=True, hide_index=True,
    )

    st.divider()
    st.subheader("Update a tutor's live availability")
    st.caption("For quick real-world changes (a tutor drops a day, adjusts their commute range, goes temporarily inactive) without editing the source workbook.")

    tutor_labels = {f"{t['name']} ({t['tutor_id']}) -- {t['current_students']}/{t['max_students']} students": t for t in all_tutors}
    chosen_label = st.selectbox("Which tutor?", list(tutor_labels.keys()))
    t = tutor_labels[chosen_label]

    track_record = bookings.tutor_track_record(t["tutor_id"])
    if track_record:
        st.info(
            f"**Track record:** {track_record['total_bookings']} booking(s), "
            f"averaging {track_record['avg_sessions_per_booking']} sessions each "
            f"({int(track_record['stickiness_rate']*100)}% reached the stickiness threshold), "
            f"{track_record['cancelled_bookings']} cancelled."
        )
    else:
        st.caption("No booking history yet for this tutor.")

    st.subheader("Coaching notes")
    notes = bookings.coaching_notes_for_tutor(t["tutor_id"])
    if notes:
        for n in notes:
            status = "✅ Resolved" if n["resolved"] else "🎯 Open"
            st.write(f"{status} -- {n['created_at']}: {n['note']}")
            if not n["resolved"]:
                if st.button("Mark resolved", key=f"tutorcoach_resolve_{n['note_id']}"):
                    bookings.resolve_coaching_note(n["note_id"])
                    st.rerun()
    else:
        st.caption("No coaching notes yet.")
    new_note = st.text_area("Add a coaching note (e.g. after reviewing their stickiness rate)", key="new_coaching_note")
    if st.button("Add note"):
        if new_note.strip():
            bookings.add_coaching_note(t["tutor_id"], new_note.strip())
            st.rerun()
        else:
            st.error("Write something before adding a note.")

    st.divider()
    st.caption(
        "Access codes are stored hashed, like a real password -- there's no way to look up an "
        "existing tutor's current code here. If they've lost it, regenerate a new one below "
        "(this invalidates the old one immediately)."
    )
    if st.button("Regenerate access code", help="Use this if a code has leaked or a tutor lost theirs -- the old code stops working immediately."):
        result = bookings.regenerate_tutor_access_code(t["tutor_id"])
        if "error" in result:
            st.error(result["error"])
        else:
            st.success(f"New code for {t['name']}: {result['access_code']} -- share this with them directly.")
            st.rerun()

    col1, col2 = st.columns(2)
    with col1:
        new_days = st.text_input("Available days", value=t["available_days"] or "")
        new_times = st.text_input("Available times", value=t["available_times"] or "")
        new_subjects = st.text_input("Subjects", value=t["subjects"] or "")
        new_format = st.selectbox("Format", ["Online", "In-Person", "Hybrid"], index=["Online", "In-Person", "Hybrid"].index(t["format"]) if t["format"] in ["Online", "In-Person", "Hybrid"] else 0)
    with col2:
        new_area_label = st.text_input(
            "General area (what families are told)", value=t["area_label"] or "",
            help="A neighborhood-level description, e.g. 'Centennial Hills'. Shown in place of the ZIP code.",
        )
        new_area = st.text_input(
            "Service area (ZIP codes / neighborhoods used for distance)", value=t["service_area"] or "",
            help="Used only for distance matching; never shown to families.",
        )
        new_miles = st.number_input("Max drive miles", value=float(t["max_drive_miles"]) if t["max_drive_miles"] is not None else 0.0, min_value=0.0)
        new_max_students = st.number_input("Max students (capacity ceiling)", value=int(t["max_students"]), min_value=0)
        new_status = st.selectbox("Status", ["Active", "Inactive"], index=0 if t["status"] == "Active" else 1)
        new_venues = st.multiselect(
            "Meets families at",
            ["Home", "Library"],
            default=[v for v in ["Home", "Library"] if v.lower() in [x.strip().lower() for x in (t["session_locations"] or "").split(",")]],
            help="'Library' covers any public venue (library, community center). A tutor not meeting at a family's home will never be matched to a family that wants sessions at home. Leave empty to clear the setting: in-person requests that name a venue then show 'More Information Needed'.",
        )
        new_limits = st.text_input(
            "Subject grade limits (optional)", value=t["subject_grade_limits"] or "",
            help="Narrower grade ranges for specific subjects, e.g. 'Math: K-5; Science: K-8'. Subjects not listed use the tutor's general grade range. Leave empty for none.",
        )

    if st.button("Save changes", type="primary"):
        result = bookings.update_tutor(
            t["tutor_id"],
            available_days=new_days or None,
            available_times=new_times or None,
            subjects=new_subjects or None,
            format=new_format,
            service_area=new_area or None,
            max_drive_miles=new_miles,
            max_students=int(new_max_students),
            status=new_status,
            session_locations=", ".join(new_venues),  # empty string clears the setting
            area_label=new_area_label,
            subject_grade_limits=new_limits,
        )
        if "error" in result:
            st.error(result["error"])
        else:
            st.success("Updated. This takes effect on the very next match Smartee runs -- no restart needed.")
            st.rerun()

with tab_gaps:
    st.subheader("Recruitment gaps -- what to look for in a future hire")
    st.caption("Same data weekly_gap_digest.py emails, visible here directly instead of waiting for that email.")
    days = st.slider("Look back how many days?", min_value=7, max_value=90, value=30)
    gaps = bookings.top_recruitment_gaps(days=days)
    if not gaps:
        st.success(f"No recruitment gaps logged in the last {days} days.")
    else:
        st.dataframe(
            gaps,
            column_config={
                "subject_needed": "Subject", "grade_level": "Grade", "service_area": "Area",
                "format": "Format", "request_count": "Requests",
            },
            use_container_width=True, hide_index=True,
        )

with tab_unpaid:
    st.subheader("Sessions with an outstanding payment")
    st.caption("Either the parent hasn't paid, the tutor hasn't been paid, or both.")
    unpaid = bookings.unpaid_sessions_report()
    if not unpaid:
        st.success("Nothing outstanding right now.")
    else:
        for s in unpaid:
            with st.expander(f"{s['session_date']} -- {s['tutor_name']} + {s['student_name']} ({'🎓 tutor-reported' if s['logged_by']=='tutor' else '📋 coordinator-logged'})"):
                col1, col2 = st.columns(2)
                with col1:
                    parent_paid = st.checkbox("Parent has paid", value=bool(s["parent_paid"]), key=f"up_pp_{s['session_id']}")
                with col2:
                    tutor_paid = st.checkbox("Tutor has been paid", value=bool(s["tutor_paid"]), key=f"up_tp_{s['session_id']}")
                if st.button("Save payment status", key=f"up_save_{s['session_id']}"):
                    bookings.update_session_payment(s["session_id"], parent_paid=parent_paid, tutor_paid=tutor_paid)
                    st.rerun()

with tab_privacy:
    st.subheader("Delete a family's data")
    st.caption(
        "Smartee tells every parent their information is used only for tutor-matching purposes. "
        "This is how that gets backed up if a family asks for their data to be deleted -- permanently "
        "removes the request and everything tied to it (matches, bookings, sessions, gap records). "
        "There's no undo."
    )
    conn = _connect()
    all_needs = conn.execute("SELECT need_id, student_name, parent_name, subject_needed, status FROM client_needs ORDER BY need_id DESC").fetchall()
    conn.close()

    if not all_needs:
        st.info("No requests on file.")
    else:
        need_del_labels = {f"{n['need_id']} -- {n['student_name']} ({n['subject_needed']}), parent: {n['parent_name']} [{n['status']}]": n["need_id"] for n in all_needs}
        chosen_del_label = st.selectbox("Which request's data should be deleted?", list(need_del_labels.keys()))
        chosen_del_id = need_del_labels[chosen_del_label]

        if "pending_delete" not in st.session_state:
            st.session_state.pending_delete = None

        if st.session_state.pending_delete != chosen_del_id:
            if st.button("Delete this family's data", type="primary"):
                st.session_state.pending_delete = chosen_del_id
                st.rerun()
        else:
            st.warning(f"This will permanently delete **{chosen_del_label}** and everything tied to it. This cannot be undone.")
            col_yes, col_no = st.columns(2)
            with col_yes:
                if st.button("Yes, permanently delete", type="primary"):
                    result = bookings.delete_client_need(chosen_del_id)
                    st.session_state.pending_delete = None
                    if "error" in result:
                        st.error(result["error"])
                    else:
                        st.success(
                            f"Deleted. Removed {result['bookings_deleted']} booking(s), "
                            f"{result['sessions_deleted']} session(s), {result['matches_deleted']} match "
                            f"record(s), {result['gaps_deleted']} gap record(s)."
                        )
                    st.rerun()
            with col_no:
                if st.button("Cancel"):
                    st.session_state.pending_delete = None
                    st.rerun()

with tab_report:
    st.subheader("Tutor stickiness -- the real success signal")
    st.caption('"Sticky" = an engagement that reached at least this many sessions, a proxy for "this became a real ongoing relationship."')
    threshold = st.slider("Sessions to count as 'sticky'", min_value=1, max_value=12, value=4)
    report = bookings.tutor_stickiness_report(min_sessions_for_sticky=threshold)

    if not report:
        st.info("No bookings logged yet -- once coordinators start confirming real bookings, this fills in.")
    else:
        st.dataframe(
            report,
            column_config={
                "tutor_id": "Tutor ID",
                "tutor_name": "Tutor",
                "total_bookings": "Total bookings",
                "sticky_bookings": "Sticky bookings",
                "cancelled_bookings": "Cancelled",
                "avg_sessions_per_booking": "Avg sessions/booking",
                "total_sessions_all_time": "Total sessions (all time)",
                "stickiness_rate": st.column_config.ProgressColumn("Stickiness rate", min_value=0, max_value=1),
            },
            use_container_width=True,
            hide_index=True,
        )


with tab_backups:
    st.subheader("Database backups")
    st.caption(
        "smartee.db is a single file with no other protection against loss or corruption -- this "
        "is the safety net. A snapshot is taken automatically once a day the dashboard is opened, "
        "and again right before any migrate_to_sqlite.py run. You can also take one manually below."
    )
    if st.button("Back up now"):
        result = backup.backup_now(reason="manual")
        if "error" in result:
            st.error(result["error"])
        else:
            st.success(f"Backed up to {result['path']} ({result['size_bytes']:,} bytes).")
        st.rerun()

    existing_backups = backup.list_backups()
    if not existing_backups:
        st.info("No backups yet.")
    else:
        st.dataframe(
            existing_backups,
            column_order=["filename", "modified", "size_bytes"],
            column_config={"filename": "File", "modified": "Taken", "size_bytes": "Size (bytes)"},
            use_container_width=True,
            hide_index=True,
        )
        st.caption(
            "To copy a backup somewhere safe (a USB drive, cloud storage), it's just a file in the "
            "backups/ folder next to smartee.db -- select one below to download it."
        )
        chosen_backup = st.selectbox("Download a backup", [b["filename"] for b in existing_backups])
        chosen_path = next(b["path"] for b in existing_backups if b["filename"] == chosen_backup)
        with open(chosen_path, "rb") as f:
            st.download_button("Download selected backup", f.read(), file_name=chosen_backup, mime="application/octet-stream")

        st.caption(
            "Restoring from a backup isn't a button here on purpose -- it's rare and high-stakes. "
            "See the restore_from_backup() docstring in backup.py for how to do it deliberately, "
            "with the app closed."
        )


with tab_transcripts:
    st.subheader("Smartee conversation transcripts")
    st.caption(
        "A real record of what Smartee actually said to each parent -- until now the only trace "
        "of a conversation was a screenshot someone happened to take. Use this to check what a "
        "parent was told, spot-check quality, or look into a question about a specific request."
    )
    conversations = conv_log.list_conversations()
    if not conversations:
        st.info("No conversations logged yet -- this fills in as parents talk to Smartee through app.py.")
    else:
        conv_labels = {}
        for c in conversations:
            label = f"{c['last_activity_at']} -- {c['turn_count']} turn(s)"
            if c["need_ids"]:
                label += f" -- request(s): {c['need_ids']}"
            if c["preview"]:
                label += f" -- \"{c['preview']}\""
            conv_labels[label] = c["conversation_id"]

        chosen_label = st.selectbox("Which conversation?", list(conv_labels.keys()))
        chosen_id = conv_labels[chosen_label]
        turns = conv_log.get_conversation(chosen_id)

        for t in turns:
            if t["role"] == "parent":
                st.chat_message("user").write(t["content"])
            elif t["role"] == "smartee":
                st.chat_message("assistant").write(t["content"])
            elif t["role"] == "tool_call":
                with st.chat_message("assistant"):
                    st.caption(f"🔧 called `{t['tool_name']}` with: {t['content']}")
            elif t["role"] == "tool_result":
                with st.chat_message("assistant"):
                    st.caption(f"↳ `{t['tool_name']}` returned: {t['content']}")


with tab_audit:
    st.subheader("Audit log")
    st.caption(
        "A real record of who/what changed real data, and when -- a booking created or its status "
        "changed, a request cancelled or deleted, a priority changed, a tutor's access code "
        "regenerated or availability edited. `actor` distinguishes you acting directly here from an "
        "action Smartee took on a parent's explicit behalf (e.g. a parent-initiated cancellation)."
    )

    filter_col1, filter_col2 = st.columns(2)
    with filter_col1:
        filter_need_id = st.text_input("Filter by Need ID (optional)").strip()
    with filter_col2:
        filter_tutor_id = st.text_input("Filter by Tutor ID (optional)").strip()

    if filter_need_id:
        entries = audit_log.for_need(filter_need_id)
    elif filter_tutor_id:
        entries = audit_log.for_tutor(filter_tutor_id)
    else:
        entries = audit_log.recent()

    if not entries:
        st.info("No audit entries match yet.")
    else:
        st.dataframe(
            entries,
            column_order=["created_at", "actor", "action", "need_id", "tutor_id", "detail"],
            column_config={
                "created_at": "When", "actor": "Actor", "action": "Action",
                "need_id": "Need ID", "tutor_id": "Tutor ID", "detail": "Detail",
            },
            use_container_width=True, hide_index=True,
        )
