"""
Tests for matching_engine.py -- the deterministic Strong/Possible/Not-a-Fit
rules engine. No database involved; these are pure-function checks.
"""

import matching_engine as me


def test_online_format_ignores_location_entirely():
    """Core rule: for a fully remote request, location is never a factor,
    no matter how far apart the tutor and family 'are' -- even with a tiny
    max_drive_miles that would fail an in-person check."""
    result = me.check_location(
        tutor_area="Summerlin", need_area="Henderson",
        tutor_format="In-Person", need_format="Online",
        tutor_max_drive_miles=1,
    )
    assert result.status == me.STRONG


def test_same_neighborhood_in_person_is_strong_fit():
    result = me.check_location(
        tutor_area="Summerlin", need_area="Summerlin",
        tutor_format="In-Person", need_format="In-Person",
        tutor_max_drive_miles=10,
    )
    assert result.status == me.STRONG


def test_far_out_of_range_drive_is_not_a_fit():
    result = me.check_location(
        tutor_area="Summerlin", need_area="Henderson",
        tutor_format="In-Person", need_format="In-Person",
        tutor_max_drive_miles=1,  # deliberately far too small a radius for a real cross-valley drive
    )
    assert result.status == me.NOT_A_FIT


def test_just_outside_range_is_possible_fit_buffer_zone():
    real_miles = me.estimate_drive_miles("Summerlin", "Henderson")
    assert real_miles is not None
    # A radius just under the real distance, but within the 1.25x buffer
    # zone, should land as Possible ("just outside range"), not a hard no.
    just_short_radius = real_miles / 1.15
    result = me.check_location(
        tutor_area="Summerlin", need_area="Henderson",
        tutor_format="In-Person", need_format="In-Person",
        tutor_max_drive_miles=just_short_radius,
    )
    assert result.status == me.POSSIBLE


def test_any_tutor_covers_subject_grade_true_when_real_coverage_exists():
    tutors = [
        {"tutor_id": "T1", "subjects": "Algebra, Geometry", "grade_levels": "6-8", "format": "Online", "status": "Active"},
        {"tutor_id": "T2", "subjects": "Chemistry", "grade_levels": "9-12", "format": "In-Person", "status": "Active"},
    ]
    assert me.any_tutor_covers_subject_grade("Algebra", 7, tutors) is True


def test_any_tutor_covers_subject_grade_false_when_no_real_coverage():
    """This is the exact bug class the user asked to fix: Smartee should
    only claim 'no tutor in ANY format' when it's actually true."""
    tutors = [
        {"tutor_id": "T1", "subjects": "Algebra, Geometry", "grade_levels": "6-8", "format": "Online", "status": "Active"},
        {"tutor_id": "T2", "subjects": "Chemistry", "grade_levels": "9-12", "format": "In-Person", "status": "Active"},
    ]
    assert me.any_tutor_covers_subject_grade("AP Spanish", 9, tutors) is False


def test_estimate_drive_miles_is_symmetric_and_positive_for_distinct_areas():
    a_to_b = me.estimate_drive_miles("Summerlin", "Henderson")
    b_to_a = me.estimate_drive_miles("Henderson", "Summerlin")
    assert a_to_b == b_to_a
    assert a_to_b > 0


def test_estimate_drive_miles_same_area_is_zero():
    assert me.estimate_drive_miles("Summerlin", "Summerlin") == 0


def test_estimate_drive_miles_unknown_area_returns_none():
    """'Las Vegas Valley' (anywhere) and typos have no fixed coordinates --
    must return None rather than crash or silently give a bogus number."""
    assert me.estimate_drive_miles("Las Vegas Valley", "Summerlin") is None
    assert me.estimate_drive_miles("Nowhereville", "Summerlin") is None


def test_check_subject_direct_overlap_is_strong():
    result = me.check_subject("Algebra, Geometry, Calculus", "Algebra")
    assert result.status == me.STRONG


def test_check_subject_no_overlap_is_not_a_fit():
    result = me.check_subject("Chemistry", "AP Spanish")
    assert result.status == me.NOT_A_FIT


def test_check_grade_within_range_is_strong():
    result = me.check_grade("6-8", 7)
    assert result.status == me.STRONG


def test_check_grade_just_outside_range_is_possible():
    result = me.check_grade("6-8", 9)
    assert result.status == me.POSSIBLE


def test_check_grade_far_outside_range_is_not_a_fit():
    result = me.check_grade("6-8", 12)
    assert result.status == me.NOT_A_FIT


def test_check_days_any_preference_is_always_strong():
    result = me.check_days("Mon, Wed", "ANY")
    assert result.status == me.STRONG


def test_check_format_hybrid_tutor_matches_anything():
    result = me.check_format("Hybrid", "Online")
    assert result.status == me.STRONG


def test_check_times_single_window_still_works():
    result = me.check_times("3:00 PM-7:00 PM", "4:00 PM-5:00 PM")
    assert result.status == me.STRONG


def test_check_times_finds_overlap_in_second_window_of_multiple():
    """Regression test for a real bug: a tutor offering two separate
    windows ('9:00 AM-11:00 AM, 3:00 PM-6:00 PM') used to have everything
    after the first comma silently dropped, so a family asking for a slot
    that only existed in the tutor's SECOND window would incorrectly get
    told there's no overlap at all."""
    result = me.check_times("9:00 AM-11:00 AM, 3:00 PM-6:00 PM", "4:00 PM-5:00 PM")
    assert result.status == me.STRONG
    assert "60" in result.detail


def test_check_times_no_overlap_across_any_window_is_not_a_fit():
    result = me.check_times("9:00 AM-11:00 AM, 3:00 PM-6:00 PM", "7:00 PM-8:00 PM")
    assert result.status == me.NOT_A_FIT


def test_parse_time_ranges_skips_unparseable_segments_without_failing():
    ranges = me.parse_time_ranges("9:00 AM-11:00 AM, not a time, 3:00 PM-6:00 PM")
    assert ranges == [(540, 660), (900, 1080)]


def test_parse_time_ranges_empty_for_blank_input():
    assert me.parse_time_ranges("") == []
    assert me.parse_time_ranges(None) == []


def test_parse_time_range_backward_compatible_single_range():
    assert me.parse_time_range("3:00 PM-7:00 PM") == (900, 1140)


# ---------------------------------------------------------------------------
# parse_days -- including the week-wraparound bug fix
# ---------------------------------------------------------------------------

def test_parse_days_simple_comma_list():
    assert me.parse_days("Mon, Wed, Fri") == {"Mon", "Wed", "Fri"}


def test_parse_days_non_wrapping_range():
    assert me.parse_days("Mon-Fri") == {"Mon", "Tue", "Wed", "Thu", "Fri"}


def test_parse_days_mix_of_list_and_range():
    assert me.parse_days("Mon, Wed-Fri") == {"Mon", "Wed", "Thu", "Fri"}


def test_parse_days_wrapping_range_is_not_empty():
    """The real bug: DAY_ORDER[i:j+1] is an empty slice whenever the range
    wraps past the end of the week (start index > end index), which used
    to silently produce ZERO days instead of the four actually meant."""
    assert me.parse_days("Fri-Mon") == {"Fri", "Sat", "Sun", "Mon"}


def test_parse_days_wrapping_range_starting_at_week_end():
    assert me.parse_days("Sun-Tue") == {"Sun", "Mon", "Tue"}


def test_parse_days_blank_input():
    assert me.parse_days("") == set()
    assert me.parse_days(None) == set()


