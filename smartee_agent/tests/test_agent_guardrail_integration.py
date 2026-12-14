"""
Integration check: agent.run_turn actually consults usage_guard before
calling the Claude API, and returns a graceful message instead of
crashing or needing a real API key when a limit is already exceeded.
"""


def test_run_turn_blocks_before_any_api_call_when_turn_cap_exceeded(agent_mod, db, monkeypatch):
    # Deliberately do NOT set ANTHROPIC_API_KEY -- if the guardrail didn't
    # stop things before _get_client(), this would raise SmarteeError
    # instead of returning a graceful message.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    history = [{"role": "user", "content": f"message {i}"} for i in range(agent_mod.usage_guard.MAX_TURNS_PER_CONVERSATION + 1)]
    result = agent_mod.run_turn(history, conversation_id="test-convo")

    assert result[-1]["role"] == "assistant"
    text = result[-1]["content"][0]["text"]
    assert "coordinator" in text.lower()


def test_run_turn_blocks_on_daily_limit_without_api_key(agent_mod, db, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    for _ in range(agent_mod.usage_guard.DAILY_API_CALL_LIMIT):
        agent_mod.usage_guard.record_api_call()

    history = [{"role": "user", "content": "hello"}]
    result = agent_mod.run_turn(history, conversation_id="test-convo-2")

    text = result[-1]["content"][0]["text"]
    assert "limit" in text.lower()
