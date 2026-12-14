"""
Tests for the two mid-loop guardrails added to agent.run_turn's tool-use
loop: a cap on how many tool-use round trips one turn can take
(MAX_TOOL_ROUNDS_PER_TURN), and a re-check of the daily API budget on
EVERY round rather than just once before the loop starts. Before this,
a single turn that kept triggering tool calls had no ceiling at all, and
could blow straight past the daily budget before that budget was ever
checked again.

Uses a fake Anthropic client (no real API key, no network) that always
responds with a tool_use block requesting get_service_areas -- a real
tool with no side effects, so the loop keeps going indefinitely unless
one of the two new guardrails stops it.
"""

from types import SimpleNamespace


class _FakeToolUseBlock:
    type = "tool_use"
    id = "toolu_fake"
    name = "get_service_areas"
    input = {}


class _FakeResponse:
    def __init__(self):
        self.content = [_FakeToolUseBlock()]
        self.stop_reason = "tool_use"


class _FakeMessages:
    def __init__(self):
        self.call_count = 0

    def create(self, **kwargs):
        self.call_count += 1
        return _FakeResponse()


class _FakeClient:
    def __init__(self):
        self.messages = _FakeMessages()


def test_tool_round_cap_stops_an_endlessly_looping_turn(agent_mod, db, monkeypatch):
    fake_client = _FakeClient()
    monkeypatch.setattr(agent_mod, "_get_client", lambda: fake_client)

    history = [{"role": "user", "content": "hello"}]
    result = agent_mod.run_turn(history, conversation_id="test-convo-loop")

    # Stopped gracefully with a coordinator hand-off message, not an
    # unbounded loop or a crash.
    assert result[-1]["role"] == "assistant"
    text = result[-1]["content"][0]["text"]
    assert "coordinator" in text.lower()

    # Exactly MAX_TOOL_ROUNDS_PER_TURN real "API calls" were made -- the
    # round that would have exceeded the cap never called the API at all.
    assert fake_client.messages.call_count == agent_mod.usage_guard.MAX_TOOL_ROUNDS_PER_TURN


def test_daily_budget_is_rechecked_mid_loop_not_just_once(agent_mod, db, monkeypatch):
    fake_client = _FakeClient()
    monkeypatch.setattr(agent_mod, "_get_client", lambda: fake_client)

    # Two calls away from the daily limit -- the pre-flight check at the
    # top of run_turn passes (not over yet), but the loop itself should
    # hit the limit after 2 more rounds and stop BEFORE making a 3rd.
    for _ in range(agent_mod.usage_guard.DAILY_API_CALL_LIMIT - 2):
        agent_mod.usage_guard.record_api_call()

    history = [{"role": "user", "content": "hello"}]
    result = agent_mod.run_turn(history, conversation_id="test-convo-budget")

    text = result[-1]["content"][0]["text"]
    assert "limit" in text.lower()
    assert fake_client.messages.call_count == 2
    assert agent_mod.usage_guard.today_call_count() == agent_mod.usage_guard.DAILY_API_CALL_LIMIT


def test_ordinary_short_turn_is_unaffected(agent_mod, db, monkeypatch):
    """A normal turn that resolves in a couple of rounds should never see
    either guardrail -- confirms the cap doesn't interfere with real
    usage."""
    call_log = []

    class _ShortFakeMessages:
        def create(self, **kwargs):
            call_log.append(1)
            if len(call_log) == 1:
                return _FakeResponse()  # one tool call...
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="All set!")],
                stop_reason="end_turn",
            )

    fake_client = SimpleNamespace(messages=_ShortFakeMessages())
    monkeypatch.setattr(agent_mod, "_get_client", lambda: fake_client)

    history = [{"role": "user", "content": "hello"}]
    result = agent_mod.run_turn(history, conversation_id="test-convo-short")

    assert len(call_log) == 2
    assert result[-1]["content"][0].text == "All set!"
