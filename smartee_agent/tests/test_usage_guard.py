"""
Tests for usage_guard.py -- the abuse/cost guardrail on the parent chat.
"""


def _user_turns(n):
    return [{"role": "user", "content": f"message {i}"} for i in range(n)]


def test_no_block_under_all_limits(usage_guard_mod, db):
    history = _user_turns(1)
    assert usage_guard_mod.check_before_turn(history) is None


def test_blocks_once_turn_cap_exceeded(usage_guard_mod, db):
    history = _user_turns(usage_guard_mod.MAX_TURNS_PER_CONVERSATION + 1)
    message = usage_guard_mod.check_before_turn(history)
    assert message is not None
    assert "coordinator" in message.lower()


def test_does_not_block_exactly_at_turn_cap(usage_guard_mod, db):
    history = _user_turns(usage_guard_mod.MAX_TURNS_PER_CONVERSATION)
    assert usage_guard_mod.check_before_turn(history) is None


def test_blocks_overly_long_message(usage_guard_mod, db):
    history = [{"role": "user", "content": "x" * (usage_guard_mod.MAX_MESSAGE_LENGTH + 1)}]
    message = usage_guard_mod.check_before_turn(history)
    assert message is not None
    assert "long" in message.lower()


def test_allows_message_at_exactly_the_length_limit(usage_guard_mod, db):
    history = [{"role": "user", "content": "x" * usage_guard_mod.MAX_MESSAGE_LENGTH}]
    assert usage_guard_mod.check_before_turn(history) is None


def test_daily_call_counter_increments(usage_guard_mod, db):
    assert usage_guard_mod.today_call_count() == 0
    usage_guard_mod.record_api_call()
    usage_guard_mod.record_api_call()
    assert usage_guard_mod.today_call_count() == 2


def test_blocks_once_daily_limit_reached(usage_guard_mod, db):
    for _ in range(usage_guard_mod.DAILY_API_CALL_LIMIT):
        usage_guard_mod.record_api_call()

    history = _user_turns(1)
    message = usage_guard_mod.check_before_turn(history)
    assert message is not None
    assert "limit" in message.lower()


def test_does_not_block_just_under_daily_limit(usage_guard_mod, db):
    for _ in range(usage_guard_mod.DAILY_API_CALL_LIMIT - 1):
        usage_guard_mod.record_api_call()

    history = _user_turns(1)
    assert usage_guard_mod.check_before_turn(history) is None
