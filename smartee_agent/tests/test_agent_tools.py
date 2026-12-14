"""
Tests for the deterministic tool functions in agent.py -- validation,
duplicate detection, the deletion-request bridge, and the hard
never-recommend-a-full-tutor capacity filter. These call the tool_* /
DISPATCH functions directly rather than going through the Claude API, so
they run without needing ANTHROPIC_API_KEY or making any network call.
"""

import sqlite3


def _valid_need_kwargs(**overrides):
    base = dict(
        parent_name="Jane Smith",
        phone_number="7025551234",
        contact_email="jane@example.com",
        student_name="Alex Smith",
        grade_level=6,
        subject_needed="Math",
        format="Online",
        service_area="Las Vegas Valley",
        preferred_days="ANY",
        preferred_times="ANY",
    )
    base.update(overrides)
    return base


def test_create_client_need_validates_phone(agent_mod, db):
    result = agent_mod.tool_create_client_need(**_valid_need_kwargs(phone_number="123"))
    assert "error" in result


def test_create_client_need_validates_email(agent_mod, db):
    result = agent_mod.tool_create_client_need(**_valid_need_kwargs(contact_email="not-an-email"))
    assert "error" in result


def test_create_client_need_validates_parent_needs_two_words(agent_mod, db):
    result = agent_mod.tool_create_client_need(**_valid_need_kwargs(parent_name="Madonna"))
    assert "error" in result


def test_create_client_need_succeeds_with_valid_data(agent_mod, db):
    result = agent_mod.tool_create_client_need(**_valid_need_kwargs())
    assert "need_id" in result
    assert result["status"] == "recorded"


def test_create_client_need_flags_duplicate_before_creating(agent_mod, db):
    first = agent_mod.tool_create_client_need(**_valid_need_kwargs())
    assert "need_id" in first

    second = agent_mod.tool_create_client_need(**_valid_need_kwargs())
    assert second.get("possible_duplicate") is True
    assert second["existing_need_id"] == first["need_id"]

    # Confirms nothing extra was actually inserted.
    conn = sqlite3.connect(db)
    count = conn.execute("SELECT COUNT(*) FROM client_needs WHERE student_name = 'Alex Smith'").fetchone()[0]
    conn.close()
    assert count == 1


def test_create_client_need_duplicate_override_creates_a_second_request(agent_mod, db):
    first = agent_mod.tool_create_client_need(**_valid_need_kwargs())
    second = agent_mod.tool_create_client_need(**_valid_need_kwargs(confirm_despite_duplicate=True))
    assert "need_id" in second
    assert second["need_id"] != first["need_id"]


def test_create_client_need_different_subject_is_not_a_duplicate(agent_mod, db):
    agent_mod.tool_create_client_need(**_valid_need_kwargs())
    second = agent_mod.tool_create_client_need(**_valid_need_kwargs(subject_needed="Science"))
    assert "need_id" in second
    assert not second.get("possible_duplicate")


def test_request_data_deletion_tool_flags_it_for_a_coordinator(agent_mod, db):
    created = agent_mod.tool_create_client_need(**_valid_need_kwargs())
    result = agent_mod.tool_request_data_deletion(need_id=created["need_id"], note="parent asked in chat")
    assert "request_id" in result

    import bookings
    open_requests = bookings.open_deletion_requests()
    assert any(r["need_id"] == created["need_id"] for r in open_requests)


def test_find_tutor_matches_never_recommends_a_full_tutor(agent_mod, db):
    """The hard rule the user set explicitly: a tutor at capacity must
    never appear in what's recommended to a parent, even if they'd
    otherwise be the best fit."""
    created = agent_mod.tool_create_client_need(**_valid_need_kwargs(subject_needed="Math", grade_level=7))
    need_id = created["need_id"]

    # Fill every tutor to capacity so ANY match would have to come from a
    # full tutor if the filter didn't work.
    conn = sqlite3.connect(db)
    conn.execute("UPDATE tutors SET current_students = max_students, remaining_capacity = 0")
    conn.commit()
    conn.close()

    result = agent_mod.tool_find_tutor_matches(need_id)
    assert result["matches"] == []
