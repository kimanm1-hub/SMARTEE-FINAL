"""
Tests for the server-side identity check on cancel_client_need and
update_client_need (conv_log.is_need_linked), added because the only
thing stopping someone from cancelling or editing a request they merely
knew/guessed the need_id of used to be the system prompt telling Claude
to verify first -- a convention the model follows, not something the
tool itself enforced.
"""

import sqlite3


def _first_need_id(db):
    conn = sqlite3.connect(db)
    need_id = conn.execute("SELECT need_id FROM client_needs LIMIT 1").fetchone()[0]
    conn.close()
    return need_id


# ---------------------------------------------------------------------------
# conv_log.is_need_linked -- the core check, in isolation
# ---------------------------------------------------------------------------

def test_is_need_linked_false_before_any_link(conv_log_mod, db):
    assert conv_log_mod.is_need_linked("convo-1", "N001") is False


def test_is_need_linked_true_after_link(conv_log_mod, db):
    conv_log_mod.link_need("convo-1", "N001")
    assert conv_log_mod.is_need_linked("convo-1", "N001") is True


def test_is_need_linked_is_scoped_to_the_right_conversation(conv_log_mod, db):
    conv_log_mod.link_need("convo-1", "N001")
    assert conv_log_mod.is_need_linked("convo-2", "N001") is False


def test_is_need_linked_false_with_no_conversation_id(conv_log_mod, db):
    conv_log_mod.link_need("convo-1", "N001")
    assert conv_log_mod.is_need_linked(None, "N001") is False


# ---------------------------------------------------------------------------
# tool_cancel_client_need -- refuses an unverified need_id, allows a linked one
# ---------------------------------------------------------------------------

def test_cancel_without_conversation_id_is_refused(agent_mod, db):
    need_id = _first_need_id(db)
    result = agent_mod.tool_cancel_client_need(need_id)
    assert "error" in result


def test_cancel_with_unlinked_need_id_is_refused(agent_mod, db):
    need_id = _first_need_id(db)
    result = agent_mod.tool_cancel_client_need(need_id, conversation_id="some-other-convo")
    assert "error" in result


def test_cancel_a_need_id_guessed_from_a_different_conversation_is_refused(agent_mod, conv_log_mod, db):
    """The exact scenario this was built to close: someone states a
    need_id they don't actually own, in a conversation where it was never
    looked up or created."""
    need_id = _first_need_id(db)
    conv_log_mod.link_need("the-real-owners-conversation", need_id)

    result = agent_mod.tool_cancel_client_need(need_id, conversation_id="an-unrelated-conversation")
    assert "error" in result

    # And the real owner's conversation can still cancel it fine.
    allowed = agent_mod.tool_cancel_client_need(need_id, conversation_id="the-real-owners-conversation")
    assert allowed.get("status") == "cancelled"


def test_cancel_with_linked_need_id_succeeds(agent_mod, conv_log_mod, db):
    need_id = _first_need_id(db)
    conv_log_mod.link_need("convo-1", need_id)
    result = agent_mod.tool_cancel_client_need(need_id, conversation_id="convo-1")
    assert result.get("status") == "cancelled"


# ---------------------------------------------------------------------------
# tool_update_client_need -- same check
# ---------------------------------------------------------------------------

def test_update_without_conversation_id_is_refused(agent_mod, db):
    need_id = _first_need_id(db)
    result = agent_mod.tool_update_client_need(need_id, student_name="Jordan Lee")
    assert "error" in result


def test_update_with_linked_need_id_succeeds(agent_mod, conv_log_mod, db):
    need_id = _first_need_id(db)
    conv_log_mod.link_need("convo-1", need_id)
    result = agent_mod.tool_update_client_need(need_id, conversation_id="convo-1", student_name="Jordan Lee")
    assert result.get("status") == "updated"


# ---------------------------------------------------------------------------
# run_turn's dispatch loop -- create_client_need and get_request_status
# both auto-link, so a same-conversation cancel/update Just Works without
# the model needing to do anything special.
# ---------------------------------------------------------------------------

def test_get_request_status_auto_links_found_needs(agent_mod, conv_log_mod, bookings_mod, db):
    # The seeded demo requests have no phone/email on file (only
    # agent-created ones do), so create a fresh one through the real tool
    # to get a request with contact info to look up.
    created = agent_mod.tool_create_client_need(
        parent_name="Jordan Lee", student_name="Sam Lee", phone_number="7025550123",
        contact_email="jordan@example.com", grade_level=8, subject_needed="Math",
        preferred_days="Mon, Wed", preferred_times="4:00 PM-6:00 PM", format="Online",
        service_area="Valley-wide",
    )
    need_id = created["need_id"]

    # Simulate what run_turn's dispatch loop does after a real
    # get_request_status tool call: link every need_id the lookup found.
    result = agent_mod.tool_get_request_status(phone_number="7025550123")
    assert any(r["need_id"] == need_id for r in result["requests"])
    for req in result["requests"]:
        conv_log_mod.link_need("convo-after-lookup", req["need_id"])

    assert conv_log_mod.is_need_linked("convo-after-lookup", need_id) is True
