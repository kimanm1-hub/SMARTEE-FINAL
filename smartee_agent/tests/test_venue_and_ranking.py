"""
Tests for: the home-vs-library venue rule (a hard rule), "a definite no
always wins" precedence, closest-first ordering, the "more than 3 Strong
Fits" parent messaging flag, and the placeholder capacity of 10.
"""

import sqlite3

import matching_engine as me


# ------------------------------------------------------------ venue (unit)

def test_venue_library_only_tutor_is_not_a_fit_for_home():
    r = me.check_venue("Library", "Home", "In-Person")
    assert r.status == me.NOT_A_FIT
    assert "library" in r.detail.lower()


def test_venue_home_only_tutor_is_not_a_fit_for_library():
    assert me.check_venue("Home", "Library", "In-Person").status == me.NOT_A_FIT


def test_venue_tutor_accepting_both_is_strong_either_way():
    assert me.check_venue("Home, Library", "Home", "Hybrid").status == me.STRONG
    assert me.check_venue("Home, Library", "Library", "Hybrid").status == me.STRONG


def test_venue_ignored_for_online_and_when_family_has_no_preference():
    assert me.check_venue("Library", "Home", "Online").status == me.STRONG
    assert me.check_venue("Library", None, "In-Person").status == me.STRONG
    assert me.check_venue("Library", "", "In-Person").status == me.STRONG


def test_venue_unknown_tutor_locations_need_information_when_family_cares():
    assert me.check_venue("", "Home", "In-Person").status == me.NEEDS_INFO
    assert me.check_venue(None, "Home", "In-Person").status == me.NEEDS_INFO


def test_venue_is_never_softened_to_possible():
    for tutor_venues in ("Library", "Home", "Home, Library", "", None):
        for wanted in ("Home", "Library"):
            assert me.check_venue(tutor_venues, wanted, "In-Person").status != me.POSSIBLE


# ----------------------------------------------- definite "no" beats missing info

def _tutor(**overrides):
    base = dict(
        tutor_id="TX", name="Test Tutor", subjects="Algebra", grade_levels="6-10",
        available_days="Mon, Wed", available_times="3:00 PM-7:00 PM", format="Hybrid",
        service_area="Summerlin", max_drive_miles=20, remaining_capacity=3,
        session_locations="Home, Library", status="Active",
    )
    base.update(overrides)
    return base


def _need(**overrides):
    base = dict(
        need_id="X1", subject_needed="Algebra", grade_level=8, preferred_days="Mon, Wed",
        preferred_times="4:00 PM-6:00 PM", format="In-Person", service_area="Summerlin",
        session_location_type="Home",
    )
    base.update(overrides)
    return base


def test_definite_no_wins_over_missing_information():
    # Library-only AND hours blank: still a hard Not a Fit for a home request.
    result = me.evaluate_match(_tutor(session_locations="Library", available_times=""), _need())
    assert result.fit_category == me.NOT_A_FIT


def test_missing_information_alone_still_needs_information():
    result = me.evaluate_match(_tutor(available_times=""), _need())
    assert result.fit_category == me.NEEDS_INFO


def test_venue_mismatch_is_in_the_notes_for_the_coordinator():
    result = me.evaluate_match(_tutor(session_locations="Library"), _need())
    assert result.fit_category == me.NOT_A_FIT
    assert "only meets at" in result.location_format_notes


# --------------------------------------------------------------- ordering

def test_closest_tutor_comes_first_within_the_same_category():
    near = _tutor(tutor_id="NEAR", name="Near", service_area="89135")
    far = _tutor(tutor_id="FAR", name="Far", service_area="89014")
    results = me.find_matches_for_need(_need(service_area="89135", session_location_type="Home"), [far, near])
    assert [r.tutor_id for r in results[:2]] == ["NEAR", "FAR"]
    assert results[0].distance_miles < results[1].distance_miles


def test_category_still_beats_distance():
    close_but_weaker = _tutor(tutor_id="C", name="Close", service_area="89135", subjects="Geometry")  # related, not direct
    far_but_strong = _tutor(tutor_id="S", name="Strong", service_area="89014")
    results = me.find_matches_for_need(_need(service_area="89135"), [close_but_weaker, far_but_strong])
    assert results[0].tutor_id == "S"


def test_no_distance_for_online_requests():
    result = me.evaluate_match(_tutor(), _need(format="Online", service_area="Las Vegas Valley", session_location_type=None))
    assert result.distance_miles is None


# -------------------------------------------------------- the real roster

def _roster(db):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM tutors ORDER BY tutor_id")]
    conn.close()
    return rows


def test_every_tutor_has_session_locations_and_placeholder_capacity_of_ten(db):
    for t in _roster(db):
        assert t["session_locations"], t["name"]
        assert t["max_students"] == 10, t["name"]
        assert t["remaining_capacity"] == 10, t["name"]


def test_alicia_and_robert_are_library_only_everyone_else_does_both(db):
    by_name = {t["name"]: t["session_locations"] for t in _roster(db)}
    assert by_name["Alicia Herrera"] == "Library"
    assert by_name["Robert LeMoyne"] == "Library"
    others = {n: v for n, v in by_name.items() if n not in ("Alicia Herrera", "Robert LeMoyne")}
    assert all(v == "Home, Library" for v in others.values())


def test_library_only_tutors_can_never_match_a_home_request(db):
    tutors = _roster(db)
    # A request both would otherwise be perfect for: Robert (calculus) / Alicia (biology), online-free.
    for subject, grade, name, area in (("Calculus", 11, "Robert LeMoyne", "89014"), ("Biology", 9, "Alicia Herrera", "89121")):
        need = _need(subject_needed=subject, grade_level=grade, service_area=area, session_location_type="Home",
                     preferred_days="Tue", preferred_times="2:00 PM-4:00 PM", format="In-Person")
        by_name = {r.tutor_name: r.fit_category for r in me.find_matches_for_need(need, tutors)}
        assert by_name[name] == me.NOT_A_FIT
        need["session_location_type"] = "Library"
        by_name = {r.tutor_name: r.fit_category for r in me.find_matches_for_need(need, tutors)}
        assert by_name[name] == me.STRONG


# ------------------------------------------------- agent: top 3 + messaging

def _create(agent_mod, **overrides):
    base = dict(
        parent_name="Jane Smith", phone_number="7025551234", contact_email="jane@example.com",
        student_name="Alex Smith", grade_level=8, subject_needed="Algebra", format="In-Person",
        service_area="89135", session_location_type="Library", preferred_days="Mon, Wed",
        preferred_times="4:00 PM-6:00 PM",
    )
    base.update(overrides)
    result = agent_mod.tool_create_client_need(**base)
    assert "need_id" in result, result
    return result["need_id"]


def test_more_than_three_strong_flags_distance_ranked_top_three(agent_mod):
    need_id = _create(agent_mod)
    payload = agent_mod.tool_find_tutor_matches(need_id)
    assert len(payload["matches"]) == 3
    assert all(m["fit_category"] == "Strong Fit" for m in payload["matches"])
    assert payload["more_strong_matches_available"] is True
    assert payload["ranking_basis"] == "distance"


def test_online_request_flags_more_but_not_distance(agent_mod):
    need_id = _create(agent_mod, format="Online", service_area="Las Vegas Valley", session_location_type=None,
                      subject_needed="Calculus", grade_level=12, preferred_days="Tue, Thu", preferred_times="5:00 PM-7:00 PM")
    payload = agent_mod.tool_find_tutor_matches(need_id)
    assert payload["more_strong_matches_available"] is True
    assert payload["ranking_basis"] == "none"


def test_no_flag_when_three_or_fewer_strong(agent_mod):
    need_id = _create(agent_mod, subject_needed="Violin", grade_level=3)  # nobody teaches this
    payload = agent_mod.tool_find_tutor_matches(need_id)
    assert "more_strong_matches_available" not in payload
    strong = [m for m in payload["matches"] if m["fit_category"] == "Strong Fit"]
    assert len(strong) <= 3


def test_not_a_fit_tutors_are_never_shown_to_parents(agent_mod):
    need_id = _create(agent_mod, session_location_type="Home", subject_needed="Calculus", grade_level=11,
                      service_area="89014", preferred_days="Tue", preferred_times="2:00 PM-4:00 PM")
    payload = agent_mod.tool_find_tutor_matches(need_id)
    assert all(m["fit_category"] != "Not a Fit" for m in payload["matches"])
    assert "Robert LeMoyne" not in [m["tutor_name"] for m in payload["matches"]]


# --------------------------------------------------------- browse tool

def test_browse_refuses_in_person_without_a_venue(agent_mod):
    result = agent_mod.tool_browse_tutors("Calculus", 11, "In-Person", "89014")
    assert "error" in result and "home" in result["error"].lower()


def test_browse_never_lists_library_only_tutors_for_home(agent_mod):
    for subject, grade, area in (("Calculus", 11, "89014"), ("Biology", 9, "89121")):
        home = agent_mod.tool_browse_tutors(subject, grade, "In-Person", area, session_location_type="Home")
        names = [t["tutor_name"] for t in home["tutors"]]
        assert "Robert LeMoyne" not in names and "Alicia Herrera" not in names
    lib = agent_mod.tool_browse_tutors("Calculus", 11, "In-Person", "89014", session_location_type="Library")
    assert "Robert LeMoyne" in [t["tutor_name"] for t in lib["tutors"]]


def test_browse_never_lists_not_a_fit_tutors(agent_mod):
    result = agent_mod.tool_browse_tutors("Calculus", 11, "Online", session_location_type=None)
    assert result["tutors"]
    assert all(t["fit_category"] != "Not a Fit" for t in result["tutors"])
    # a K-5-only tutor must not be offered for an 11th-grade request
    assert "Christina Pace" not in [t["tutor_name"] for t in result["tutors"]]


# ------------------------------------------------ naming a specific tutor

def test_named_tutor_lookup_finds_real_tutor_outside_the_top_three(agent_mod):
    need_id = _create(agent_mod, format="Online", service_area="Las Vegas Valley", session_location_type=None,
                      subject_needed="Math", grade_level=6, preferred_days="ANY", preferred_times="3:00 PM-7:00 PM")
    out = agent_mod.tool_check_tutor_fit("Matthew Kimani", need_id)
    assert out["found"] is True and out["tutor_name"] == "Matthew Kimani"
    assert out["fit_category"] in ("Strong Fit", "Possible Fit")
    assert agent_mod.tool_check_tutor_fit("matthew", need_id)["tutor_name"] == "Matthew Kimani"


def test_named_tutor_lookup_unknown_name_and_not_a_fit(agent_mod):
    need_id = _create(agent_mod, format="Online", service_area="Las Vegas Valley", session_location_type=None,
                      subject_needed="Calculus", grade_level=11, preferred_days="Tue", preferred_times="5:00 PM-7:00 PM")
    assert agent_mod.tool_check_tutor_fit("Nobody Real", need_id)["found"] is False
    out = agent_mod.tool_check_tutor_fit("Christina Pace", need_id)   # K-5 only
    assert out["found"] is True and out["fit_category"] == "Not a Fit"
    assert "email" not in out and "phone" not in out


def test_named_tutor_tool_is_registered_and_in_the_prompt(agent_mod):
    assert "check_tutor_fit" in agent_mod.DISPATCH
    assert any(t["name"] == "check_tutor_fit" for t in agent_mod.TOOLS)
    assert "check_tutor_fit" in agent_mod.SYSTEM_PROMPT


# ------------------------------------------ full list of strong matches

def test_full_strong_list_contains_everyone_beyond_the_top_three(agent_mod):
    need_id = _create(agent_mod, format="Online", service_area="Las Vegas Valley", session_location_type=None,
                      subject_needed="Math", grade_level=6, preferred_days="ANY", preferred_times="3:00 PM-7:00 PM")
    top = agent_mod.tool_find_tutor_matches(need_id)
    assert top["more_strong_matches_available"] is True
    full = agent_mod.tool_list_all_strong_matches(need_id)
    names = [m["tutor_name"] for m in full["strong_matches"]]
    assert len(names) > 3
    assert names[:3] == [m["tutor_name"] for m in top["matches"]]       # same order, top 3 first
    assert [m["rank"] for m in full["strong_matches"]] == list(range(1, len(names) + 1))
    assert "email" not in str(full).lower() and "phone" not in str(full).lower()


def test_full_strong_list_excludes_not_a_fit_and_unknown_need(agent_mod):
    need_id = _create(agent_mod, format="Online", service_area="Las Vegas Valley", session_location_type=None,
                      subject_needed="Calculus", grade_level=11, preferred_days="Tue", preferred_times="5:00 PM-7:00 PM")
    names = [m["tutor_name"] for m in agent_mod.tool_list_all_strong_matches(need_id)["strong_matches"]]
    assert "Christina Pace" not in names
    assert "error" in agent_mod.tool_list_all_strong_matches("NOPE")


def test_full_list_tool_is_registered_and_prompted(agent_mod):
    assert "list_all_strong_matches" in agent_mod.DISPATCH
    assert any(t["name"] == "list_all_strong_matches" for t in agent_mod.TOOLS)
    assert "list_all_strong_matches" in agent_mod.SYSTEM_PROMPT
