"""General-area labels (no ZIPs shown to families), clearing a tutor's venues,
and per-subject grade limits."""

import re
import sqlite3

import matching_engine as me


def _roster(db):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM tutors ORDER BY tutor_id")]
    conn.close()
    return rows


def _need(**o):
    base = dict(need_id="X", subject_needed="Algebra", grade_level=8, preferred_days="Mon, Wed",
                preferred_times="4:00 PM-6:00 PM", format="In-Person", service_area="Summerlin",
                session_location_type="Library")
    base.update(o)
    return base


# ------------------------------------------------------------ area labels

def test_every_tutor_has_a_general_area_and_matthew_is_centennial_hills(db):
    by = {t["name"]: t for t in _roster(db)}
    assert all(t["area_label"] for t in by.values())
    assert by["Matthew Kimani"]["area_label"] == "Centennial Hills"


def test_parent_facing_text_never_contains_a_tutor_zip(db):
    tutors = _roster(db)
    zips = {z.strip() for t in tutors for z in t["service_area"].split(",") if re.fullmatch(r"\d{5}", z.strip())}
    for need_zip in ("89135", "89014", "89121"):
        for r in me.find_matches_for_need(_need(service_area=need_zip), tutors):
            text = " ".join([r.why_fits or "", r.concerns or "", r.location_format_notes or "", r.summary or ""])
            for z in zips:
                if z != need_zip:
                    assert z not in text, (r.tutor_name, z)


def test_location_detail_uses_the_label():
    r = me.check_location("89149", "Summerlin", "Hybrid", "In-Person", 20, "Centennial Hills")
    assert "Centennial Hills" in r.detail and "89149" not in r.detail


# ------------------------------------------------------ per-subject limits

def test_parse_subject_grade_limits():
    assert [(s, rng) for s, _, rng in me.parse_subject_grade_limits("Math: K-5; Reading: K-12")] == [("Math", (0, 5)), ("Reading", (0, 12))]
    assert me.parse_subject_grade_limits("") == [] and me.parse_subject_grade_limits(None) == []


def test_subject_limit_narrows_only_that_subject():
    limits = "Math: K-5"
    assert me.check_grade("K-12", 10, limits, "Math").status == me.NOT_A_FIT
    assert me.check_grade("K-12", 10, limits, "Algebra").status == me.NOT_A_FIT   # same family
    assert me.check_grade("K-12", 10, limits, "Reading").status == me.STRONG
    assert me.check_grade("K-12", 3, limits, "Math").status == me.STRONG
    assert me.check_grade("K-12", 10, None, "Math").status == me.STRONG


def test_sophia_is_not_a_fit_for_high_school_math_but_fine_for_reading(db):
    tutors = [t for t in _roster(db) if t["name"] == "Sophia Salinas"]
    hs_math = me.find_matches_for_need(_need(subject_needed="Math", grade_level=10, format="Online", service_area="Las Vegas Valley", session_location_type=None, preferred_days="Mon", preferred_times="5:00 PM-7:00 PM"), tutors)[0]
    assert hs_math.fit_category == me.NOT_A_FIT
    hs_read = me.find_matches_for_need(_need(subject_needed="Reading", grade_level=10, format="Online", service_area="Las Vegas Valley", session_location_type=None, preferred_days="Mon", preferred_times="5:00 PM-7:00 PM"), tutors)[0]
    assert hs_read.fit_category == me.STRONG
    k5_math = me.find_matches_for_need(_need(subject_needed="Math", grade_level=3, format="Online", service_area="Las Vegas Valley", session_location_type=None, preferred_days="Mon", preferred_times="5:00 PM-7:00 PM"), tutors)[0]
    assert k5_math.fit_category == me.STRONG


# ---------------------------------------------------- dashboard-side edits

def test_coordinator_can_clear_a_tutors_venues(agent_mod, db):
    import bookings
    out = bookings.update_tutor("T003", session_locations="")
    assert out["session_locations"] == ""
    tutor = [t for t in _roster(db) if t["tutor_id"] == "T003"][0]
    assert me.check_venue(tutor["session_locations"], "Home", "In-Person").status == me.NEEDS_INFO


def test_area_label_and_limits_are_editable(agent_mod):
    import bookings
    out = bookings.update_tutor("T003", area_label="Summerlin", subject_grade_limits="Calculus: 9-12")
    assert out["area_label"] == "Summerlin" and out["subject_grade_limits"] == "Calculus: 9-12"
