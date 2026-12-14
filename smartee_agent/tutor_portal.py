"""
tutor_portal.py

A THIRD, separate app -- distinct from app.py (parent-facing chat) and
coordinator_dashboard.py (coordinator-only). This is where a tutor logs
their own sessions.

Access control: a tutor enters their access code (from the tutors table,
generated during migration and stable across re-runs) and can only ever
see and log sessions against THEIR OWN bookings -- never another tutor's
students or contact info. This is a lightweight shared-secret code, not
real password authentication -- appropriate for an internal tool with a
small trusted group of tutors, not something to treat as production-grade
security. Once this moves to Supabase, real per-tutor auth + Row Level
Security should replace this entirely.

Every session a tutor logs here is tagged logged_by='tutor' in the
database -- nothing is hidden. A coordinator can filter to tutor-reported
sessions and spot-check them in coordinator_dashboard.py. This transparency
is what makes tutor self-reporting trustworthy without requiring every
session to be separately confirmed by someone else.

Run with:
    streamlit run tutor_portal.py
"""

import streamlit as st

import bookings
import security
import theme

st.set_page_config(page_title="Smartee Spots -- Tutor Portal", page_icon="🎓")
theme.inject_custom_css()
theme.branded_header("Tutor Portal", "Log your sessions -- visible to your coordinator, including who logged it")

if "tutor" not in st.session_state:
    st.session_state.tutor = None

if not st.session_state.tutor:
    lockout = security.check_lockout(scope="tutor_portal")
    if lockout["locked"]:
        minutes, seconds = divmod(lockout["seconds_remaining"], 60)
        st.error(
            f"Too many incorrect codes -- locked for another {minutes}m {seconds}s. "
            "This resets automatically once the lockout expires."
        )
        st.stop()

    code = st.text_input("Enter your access code", max_chars=6).strip()
    if st.button("Log in"):
        tutor = bookings.verify_tutor_access_code(code)
        if tutor:
            security.record_successful_login(scope="tutor_portal")
            st.session_state.tutor = tutor
            st.rerun()
        else:
            result = security.record_failed_login(scope="tutor_portal")
            if result["locked"]:
                st.error(f"Too many incorrect codes -- locked for {security.LOCKOUT_MINUTES} minutes.")
            else:
                st.error(
                    f"That code wasn't recognized. {result['attempts_remaining']} attempt(s) left "
                    "before a temporary lockout. Double check it with your coordinator."
                )
    st.stop()

tutor = st.session_state.tutor
st.success(f"Logged in as {tutor['name']}")
if st.button("Log out"):
    st.session_state.tutor = None
    st.rerun()

track_record = bookings.tutor_track_record(tutor["tutor_id"])
if track_record:
    st.subheader("Your track record")
    col1, col2, col3 = st.columns(3)
    col1.metric("Total students", track_record["total_bookings"])
    col2.metric("Avg. sessions per student", track_record["avg_sessions_per_booking"])
    col3.metric("Families still going strong", f"{int(track_record['stickiness_rate']*100)}%")
    st.caption("This is your real logged history -- families coming back for more sessions is the strongest sign tutoring is going well.")

st.divider()
st.subheader("Your active students")

my_bookings = bookings.bookings_for_tutor(tutor["tutor_id"])
active = [b for b in my_bookings if b["status"] in ("Confirmed", "Active")]
past = [b for b in my_bookings if b["status"] in ("Completed", "Cancelled")]

if not active:
    st.info("You don't have any active bookings on file yet. Check with your coordinator if this looks wrong.")
else:
    booking_labels = {
        f"{b['student_name']} -- {b['subject_needed']} ({b['sessions_completed']} sessions so far)": b
        for b in active
    }
    chosen_label = st.selectbox("Which student is this session for?", list(booking_labels.keys()))
    chosen = booking_labels[chosen_label]

    session_date = st.date_input("Session date")
    tutor_paid = st.checkbox("I've been paid for this session")
    notes = st.text_area("Notes (optional)")

    # Two-step confirm, so a misclick can't silently create an entry --
    # there's no self-edit once logged, on purpose (see module docstring),
    # so this is the only safety net before that point.
    if "pending_log" not in st.session_state:
        st.session_state.pending_log = None

    if st.session_state.pending_log is None:
        if st.button("Log this session", type="primary"):
            st.session_state.pending_log = {
                "booking_id": chosen["booking_id"], "student_name": chosen["student_name"],
                "session_date": str(session_date), "tutor_paid": tutor_paid, "notes": notes or None,
            }
            st.rerun()
    else:
        p = st.session_state.pending_log
        st.warning(f"Confirm: log a session for **{p['student_name']}** on **{p['session_date']}**, paid: **{p['tutor_paid']}**?")
        col_yes, col_no = st.columns(2)
        with col_yes:
            if st.button("Yes, confirm", type="primary"):
                result = bookings.log_session(
                    p["booking_id"], p["session_date"], logged_by="tutor",
                    parent_paid=False,  # a tutor can only honestly attest to their OWN payment, not the parent's
                    tutor_paid=p["tutor_paid"], notes=p["notes"],
                )
                st.session_state.pending_log = None
                if "error" in result:
                    st.error(result["error"])
                else:
                    st.success(f"Logged! {p['student_name']} now has {result['sessions_completed']} session(s) recorded.")
                st.rerun()
        with col_no:
            if st.button("Cancel"):
                st.session_state.pending_log = None
                st.rerun()

    st.divider()
    st.subheader("Your logged sessions for this student")
    session_log = bookings.list_sessions(chosen["booking_id"])
    if not session_log:
        st.caption("No sessions logged yet for this student.")
    else:
        for s in session_log:
            with st.container(border=True):
                st.write(f"**{s['session_date']}**  --  you marked: {'paid' if s['tutor_paid'] else 'not yet paid'}  --  parent side: {'paid' if s['parent_paid'] else 'not yet paid (set by your coordinator)'}")
                if s.get("notes"):
                    st.caption(f"Notes: {s['notes']}")
                if s["flagged_for_correction"]:
                    st.caption(f"🚩 Flagged for correction: \"{s['flag_note']}\" -- your coordinator will review this.")
                else:
                    with st.popover("Something wrong with this entry?"):
                        flag_note = st.text_area("What's incorrect?", key=f"flagnote_{s['session_id']}")
                        if st.button("Flag for correction", key=f"flagbtn_{s['session_id']}"):
                            if flag_note.strip():
                                bookings.flag_session_for_correction(s["session_id"], flag_note.strip())
                                st.rerun()
                            else:
                                st.error("Say what's wrong so your coordinator knows what to fix.")

if past:
    st.divider()
    st.subheader("Your past students")
    st.caption("Engagements that have ended. Read-only -- contact your coordinator about anything here.")
    for b in past:
        st.write(f"- {b['student_name']} -- {b['subject_needed']} -- {b['status']} -- {b['sessions_completed']} total session(s)")

st.divider()
st.caption("Only your own students are shown here. If something looks missing or wrong, contact your coordinator directly.")
