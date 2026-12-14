"""
Tests for the features the real 16-tutor roster needed (per-day hours,
ZIP-code distance, level-word subject matching) plus sanity checks on the
roster data itself, so a typo in the workbook is caught here and not by a
parent getting a wrong match.
"""

import sqlite3

import matching_engine as me


# --------------------------------------------------------------- per-day hours

def test_parse_schedule_per_day_groups():
    sched = me.parse_schedule("Mon-Tue 6:00 PM-10:00 PM; Wed 12:00 PM-3:00 PM, 5:00 PM-9:00 PM")
    assert sched["Mon"] == [(1080, 1320)]
    assert sched["Tue"] == [(1080, 1320)]
    assert sched["Wed"] == [(720, 900), (1020, 1260)]
    assert "Thu" not in sched


def test_parse_schedule_returns_none_for_plain_time_strings():
    assert me.parse_schedule("3:00 PM-7:00 PM") is None
    assert me.parse_schedule("9:00 AM-11:00 AM, 3:00 PM-6:00 PM") is None
    assert me.parse_schedule("") is None
    assert me.parse_schedule(None) is None


def test_per_day_hours_strong_when_every_requested_day_overlaps():
    tutor = "Mon 10:00 AM-8:00 PM; Wed 1:00 PM-7:00 PM"
    result = me.check_times(tutor, "4:00 PM-6:00 PM", "Mon, Wed")
    assert result.status == me.STRONG


def test_per_day_hours_possible_when_only_some_requested_days_overlap():
    # Mon works, Wed hours end before the request starts.
    tutor = "Mon 10:00 AM-8:00 PM; Wed 10:00 AM-3:00 PM"
    result = me.check_times(tutor, "4:00 PM-6:00 PM", "Mon, Wed")
    assert result.status == me.POSSIBLE
    assert "Mon" in result.detail and "Wed" in result.detail


def test_per_day_hours_not_a_fit_when_no_requested_day_overlaps():
    tutor = "Mon 8:00 AM-10:00 AM; Wed 8:00 AM-10:00 AM"
    assert me.check_times(tutor, "4:00 PM-6:00 PM", "Mon, Wed").status == me.NOT_A_FIT


def test_per_day_hours_does_not_borrow_another_days_window():
    # Old behavior would pool every window together and call this a match;
    # the tutor is only free in the evening on Tuesday, not Monday.
    tutor = "Mon 8:00 AM-10:00 AM; Tue 5:00 PM-9:00 PM"
    assert me.check_times(tutor, "6:00 PM-8:00 PM", "Mon").status == me.NOT_A_FIT
    assert me.check_times(tutor, "6:00 PM-8:00 PM", "Tue").status == me.STRONG


def test_per_day_hours_tutor_with_no_hours_on_requested_day():
    result = me.check_times("Mon 10:00 AM-8:00 PM", "4:00 PM-6:00 PM", "Sat")
    assert result.status == me.NOT_A_FIT


def test_blank_tutor_hours_need_information_not_a_failure():
    assert me.check_times("", "4:00 PM-6:00 PM", "Mon").status == me.NEEDS_INFO


# ------------------------------------------------------------------ ZIP codes

def test_zip_code_is_a_known_area_and_unknown_text_is_not():
    assert me.is_known_area("89149")
    assert me.is_known_area("Summerlin")
    assert me.is_known_area("Downtown Las Vegas")
    assert me.is_known_area("Las Vegas Valley")
    assert not me.is_known_area("Atlantis")
    assert not me.is_known_area("99999")


def test_same_zip_is_zero_miles():
    assert me.estimate_drive_miles("89149", "89149") == 0


def test_multi_zip_tutor_uses_the_closest_base():
    miles, tutor_label, _ = me.nearest_distance("89014, 89149", "Summerlin")
    assert tutor_label == "89149"
    assert miles < me.estimate_drive_miles("89014", "Summerlin")


def test_check_location_with_zip_and_radius():
    near = me.check_location("89149", "Summerlin", "Hybrid", "In-Person", 20)
    assert near.status == me.STRONG
    far = me.check_location("89014", "Skye Canyon", "Hybrid", "In-Person", 5)
    assert far.status == me.NOT_A_FIT


# -------------------------------------------------------------------- subjects

def test_level_words_do_not_make_a_subject_different():
    assert me.check_subject("Math, Reading", "Elementary Math").status == me.STRONG
    assert me.check_subject("Algebra", "Algebra II").status == me.STRONG
    assert me.check_subject("Science", "General Science").status == me.STRONG


def test_family_keywords_match_word_starts_only():
    # 'art' must not match inside 'Earth'
    assert "art" not in me._families_for("Earth Science")
    assert "art" in me._families_for("Art, Reading")


def test_new_subject_families_give_related_matches():
    assert me.check_subject("Piano", "Music Theory").status == me.POSSIBLE
    assert me.check_subject("Economics", "Econometrics").status == me.POSSIBLE
    assert me.check_subject("Korean", "Spanish").status == me.POSSIBLE


# --------------------------------------------- the real roster, as loaded

def _tutors(db):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM tutors ORDER BY tutor_id")]
    conn.close()
    return rows


def _need(**overrides):
    base = dict(
        need_id="X1", subject_needed="Algebra", grade_level=8, preferred_days="Mon, Wed",
        preferred_times="4:00 PM-6:00 PM", format="In-Person", service_area="Summerlin",
    )
    base.update(overrides)
    return base


def test_roster_is_the_sixteen_real_tutors(db):
    tutors = _tutors(db)
    assert [t["tutor_id"] for t in tutors] == [f"T{i:03d}" for i in range(1, 17)]
    names = {t["name"] for t in tutors}
    for expected in ("Sophia Salinas", "Matthew Kimani", "Robert LeMoyne", "Lupe Aparicio", "Josh Quinlan"):
        assert expected in names


def test_every_tutor_row_is_parseable(db):
    for t in _tutors(db):
        assert me.parse_grade_range(t["grade_levels"]) is not None, t["name"]
        assert me.parse_days(t["available_days"]), t["name"]
        assert me._points_for(t["service_area"]), f"{t['name']}: service area not placeable"
        assert t["max_drive_miles"] and t["max_drive_miles"] > 0, t["name"]
        assert t["format"] == "Hybrid", t["name"]
        assert t["remaining_capacity"] > 0, t["name"]
        if t["name"] != "Lupe Aparicio":
            assert me.parse_schedule(t["available_times"]) or me.parse_time_ranges(t["available_times"]), t["name"]


def test_only_lupe_is_missing_hours(db):
    missing = [t["name"] for t in _tutors(db) if not (t["available_times"] or "").strip()]
    assert missing == ["Lupe Aparicio"]


def test_max_drive_miles_come_from_the_workbook_not_an_estimate(db):
    by_name = {t["name"]: t for t in _tutors(db)}
    assert by_name["Alicia Herrera"]["max_drive_miles"] == 5
    assert by_name["An Do"]["max_drive_miles"] == 5
    assert by_name["Madison Rivera"]["max_drive_miles"] == 10
    assert by_name["Robert LeMoyne"]["max_drive_miles"] == 20


def test_grade_range_keeps_young_tutors_off_high_school_requests(db):
    tutors = _tutors(db)
    results = me.find_matches_for_need(_need(subject_needed="Calculus", grade_level=12, format="Online", service_area="Las Vegas Valley", preferred_days="Tue", preferred_times="5:00 PM-7:00 PM"), tutors)
    by_name = {r.tutor_name: r.fit_category for r in results}
    assert by_name["Christina Pace"] == me.NOT_A_FIT        # K-5 only
    assert by_name["Brady Crouch"] == me.STRONG
    assert by_name["Robert LeMoyne"] == me.STRONG


def test_per_day_availability_changes_a_real_match(db):
    tutors = _tutors(db)
    # Matthew is free Monday 10-8 but Wednesday only 10-3 and 6:30-7:30.
    results = me.find_matches_for_need(_need(), tutors)
    by_name = {r.tutor_name: r.fit_category for r in results}
    assert by_name["Matthew Kimani"] == me.POSSIBLE   # Wed 4-6 PM falls in his gap
    assert by_name["Brady Crouch"] == me.STRONG       # all hours Mon-Sat


def test_small_radius_tutor_excluded_from_far_in_person_request(db):
    tutors = _tutors(db)
    # Alicia (89121, 5 miles) is nowhere near Summerlin.
    results = me.find_matches_for_need(_need(subject_needed="Biology", grade_level=9, preferred_days="Mon", preferred_times="2:00 PM-4:00 PM"), tutors)
    by_name = {r.tutor_name: r for r in results}
    assert by_name["Alicia Herrera"].fit_category == me.NOT_A_FIT
    assert "commute range" in by_name["Alicia Herrera"].location_format_notes
    # ...but Online removes geography entirely.
    online = me.find_matches_for_need(_need(subject_needed="Biology", grade_level=9, format="Online", service_area="Las Vegas Valley", preferred_days="Mon", preferred_times="2:00 PM-4:00 PM"), tutors)
    assert {r.tutor_name: r.fit_category for r in online}["Alicia Herrera"] == me.STRONG


def test_lupe_shows_more_information_needed_instead_of_a_guess(db):
    tutors = _tutors(db)
    need = _need(subject_needed="Reading", grade_level=2, service_area="Downtown Las Vegas", preferred_days="Tue", preferred_times="5:00 PM-6:30 PM")
    by_name = {r.tutor_name: r for r in me.find_matches_for_need(need, tutors)}
    assert by_name["Lupe Aparicio"].fit_category == me.NEEDS_INFO
    assert "Times" in by_name["Lupe Aparicio"].missing_information


# ------------------------------------------------ get_service_areas tool

def test_service_area_tool_recognizes_zip_and_counts_reachable_tutors(agent_mod):
    result = agent_mod.tool_get_service_areas("89135")
    assert result["recognized"] is True
    assert result["tutors_who_travel_there"] > 0


def test_service_area_tool_rejects_unplaceable_area(agent_mod):
    result = agent_mod.tool_get_service_areas("Atlantis")
    assert result["recognized"] is False


def test_service_area_tool_reports_zero_for_unreachable_area(agent_mod):
    result = agent_mod.tool_get_service_areas("89025")  # Moapa Valley, far outside the valley
    assert result["recognized"] is True
    assert result["tutors_who_travel_there"] == 0


def test_service_area_tool_without_area_lists_bases(agent_mod):
    result = agent_mod.tool_get_service_areas()
    assert "Centennial Hills" in result["tutor_base_areas"]
    assert "Henderson" in result["tutor_base_areas"]
    # general areas only -- never ZIP codes
    assert not any(any(ch.isdigit() for ch in a) for a in result["tutor_base_areas"])
