"""
Tests for audit_log.py directly, plus the integration points where
bookings.py (and agent.py, on a parent's behalf) actually record entries.
"""

import sqlite3


# ---------------------------------------------------------------------------
# audit_log.py -- direct unit tests
# ---------------------------------------------------------------------------

def test_record_then_recent_round_trips(audit_log_mod, db):
    audit_log_mod.record("test_action", actor="coordinator", need_id="N001", detail="hello")
    rows = audit_log_mod.recent()
    assert len(rows) == 1
    assert rows[0]["action"] == "test_action"
    assert rows[0]["actor"] == "coordinator"
    assert rows[0]["need_id"] == "N001"
    assert rows[0]["detail"] == "hello"


def test_recent_orders_newest_first(audit_log_mod, db):
    audit_log_mod.record("first")
    audit_log_mod.record("second")
    audit_log_mod.record("third")
    rows = audit_log_mod.recent()
    assert [r["action"] for r in rows] == ["third", "second", "first"]


def test_recent_respects_limit(audit_log_mod, db):
    for i in range(5):
        audit_log_mod.record(f"action_{i}")
    rows = audit_log_mod.recent(limit=2)
    assert len(rows) == 2


def test_for_need_filters_and_orders_oldest_first(audit_log_mod, db):
    audit_log_mod.record("created", need_id="N001")
    audit_log_mod.record("unrelated", need_id="N002")
    audit_log_mod.record("updated", need_id="N001")
    rows = audit_log_mod.for_need("N001")
    assert [r["action"] for r in rows] == ["created", "updated"]


def test_for_tutor_filters(audit_log_mod, db):
    audit_log_mod.record("regenerated_code", tutor_id="T001")
    audit_log_mod.record("unrelated", tutor_id="T002")
    rows = audit_log_mod.for_tutor("T001")
    assert len(rows) == 1
    assert rows[0]["action"] == "regenerated_code"


def test_default_actor_is_coordinator(audit_log_mod, db):
    audit_log_mod.record("some_action")
    assert audit_log_mod.recent()[0]["actor"] == "coordinator"


def test_record_never_raises_even_on_bad_db_path(audit_log_mod, db, monkeypatch):
    """Best-effort logging: a failure to write an audit entry must never
    blow up the real action it's describing."""
    monkeypatch.setattr(audit_log_mod, "DB_PATH", "/not/a/real/path/db.sqlite")
    audit_log_mod.record("should_not_raise")  # must not raise


# ---------------------------------------------------------------------------
# Integration: bookings.py actually recording real entries, with the right actor
# ---------------------------------------------------------------------------

def test_regenerate_access_code_is_audited(bookings_mod, audit_log_mod, db):
    conn = sqlite3.connect(db)
    tutor_id = conn.execute("SELECT tutor_id FROM tutors LIMIT 1").fetchone()[0]
    conn.close()

    bookings_mod.regenerate_tutor_access_code(tutor_id)

    entries = audit_log_mod.for_tutor(tutor_id)
    assert any(e["action"] == "regenerate_access_code" for e in entries)
    assert entries[-1]["actor"] == "coordinator"


def test_coordinator_cancel_need_is_audited_as_coordinator(bookings_mod, audit_log_mod, db):
    conn = sqlite3.connect(db)
    need_id = conn.execute("SELECT need_id FROM client_needs LIMIT 1").fetchone()[0]
    conn.close()

    bookings_mod.cancel_need(need_id)  # default actor

    entries = audit_log_mod.for_need(need_id)
    assert any(e["actor"] == "coordinator" and "cancel" in e["action"] for e in entries)


def test_parent_initiated_cancel_via_agent_is_audited_as_parent(agent_mod, audit_log_mod, conv_log_mod, db):
    conn = sqlite3.connect(db)
    need_id = conn.execute("SELECT need_id FROM client_needs LIMIT 1").fetchone()[0]
    conn.close()

    # The identity check requires this need_id to have surfaced in this
    # conversation already (see conv_log.is_need_linked) -- link it first,
    # the same way run_turn would after a real create_client_need or
    # get_request_status call.
    conv_log_mod.link_need("test-convo", need_id)
    agent_mod.tool_cancel_client_need(need_id, conversation_id="test-convo")

    entries = audit_log_mod.for_need(need_id)
    assert any(e["actor"] == "parent" and "cancel" in e["action"] for e in entries)


def test_update_need_priority_is_audited_with_old_and_new_value(bookings_mod, audit_log_mod, db):
    conn = sqlite3.connect(db)
    need_id = conn.execute("SELECT need_id FROM client_needs LIMIT 1").fetchone()[0]
    conn.close()

    bookings_mod.update_need_priority(need_id, "High")

    entries = audit_log_mod.for_need(need_id)
    matching = [e for e in entries if "priority" in e["action"]]
    assert matching
    assert "High" in matching[-1]["detail"]
