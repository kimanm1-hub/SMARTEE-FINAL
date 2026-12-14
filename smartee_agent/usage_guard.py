"""
usage_guard.py

Basic abuse/cost guardrails for the parent-facing chat. Before this,
app.py/agent.py had no limits at all -- a runaway loop, a script, or
someone deliberately hammering the chat could run an unbounded number of
real Claude API calls with nothing noticing until the Anthropic bill
showed up. None of this is enforcement-grade (there's no per-IP tracking
here -- Streamlit doesn't give that cleanly, and it belongs with the real
web server once this is behind one), but it stops the cheap, common cases:
a conversation that goes on forever, a single giant pasted message, and a
day where total usage is clearly out of line with normal traffic.

All limits are configurable via environment variables so they can be
tuned without a code change, with reasonable defaults for a small local
deployment.
"""

import os
import sqlite3

import db_utils
from datetime import date
from pathlib import Path

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))

MAX_TURNS_PER_CONVERSATION = int(os.environ.get("SMARTEE_MAX_TURNS_PER_CONVERSATION", "50"))
MAX_MESSAGE_LENGTH = int(os.environ.get("SMARTEE_MAX_MESSAGE_LENGTH", "4000"))
DAILY_API_CALL_LIMIT = int(os.environ.get("SMARTEE_DAILY_API_CALL_LIMIT", "500"))

# Caps how many tool-use round trips a SINGLE user turn can make. Before
# this existed, agent.run_turn's tool-call loop had no ceiling at all --
# it just kept calling the real API for as long as Claude kept requesting
# tools, which (a) could run up real cost inside one single turn with
# nothing noticing until the NEXT turn's pre-flight check, and (b) meant
# DAILY_API_CALL_LIMIT could be blown well past before it was ever
# re-checked, since that check only ran once, before the loop started.
MAX_TOOL_ROUNDS_PER_TURN = int(os.environ.get("SMARTEE_MAX_TOOL_ROUNDS_PER_TURN", "12"))


def _connect():
    return db_utils.connect(DB_PATH)


def today_call_count() -> int:
    """Read-only -- used for a pre-emptive check before even starting a
    turn's work, so a day that's already over the limit never makes
    another real API call at all."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT call_count FROM daily_api_usage WHERE usage_date = ?", (date.today().isoformat(),)
        ).fetchone()
        return row["call_count"] if row else 0
    finally:
        conn.close()


def record_api_call() -> int:
    """Call this once immediately before each real client.messages.create
    call -- increments today's counter and returns the new count. A
    single user turn can trigger more than one of these (one per
    tool-use round), which is why this is separate from the once-per-turn
    today_call_count() pre-check."""
    today = date.today().isoformat()
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO daily_api_usage (usage_date, call_count) VALUES (?, 1) "
            "ON CONFLICT(usage_date) DO UPDATE SET call_count = call_count + 1",
            (today,),
        )
        conn.commit()
        row = conn.execute("SELECT call_count FROM daily_api_usage WHERE usage_date = ?", (today,)).fetchone()
        return row["call_count"]
    finally:
        conn.close()


def check_before_turn(history: list) -> str | None:
    """Pre-flight checks run once at the start of run_turn, before any API
    call is made this turn. Returns a plain-language message to show the
    person instead of continuing, or None if everything's fine.

    - Turn cap: a conversation that's gone on unusually long gets
      redirected to a human rather than continuing forever.
    - Message length: an absurdly long paste is rejected before it ever
      reaches the model (every turn resends the full history, so a huge
      message also inflates the cost of every later turn in this same
      conversation).
    - Daily call budget: if today's usage is already at/over the limit,
      stop before spending anything more, rather than checking mid-loop
      after the API call already happened.
    """
    user_turns = sum(1 for m in history if m.get("role") == "user" and isinstance(m.get("content"), str))
    if user_turns > MAX_TURNS_PER_CONVERSATION:
        return (
            "This conversation has gone on for a while -- let's continue this with a Smartee Spots "
            "coordinator directly rather than here. If you've already shared your request, a "
            "coordinator can pick up right where this left off."
        )

    if history and history[-1].get("role") == "user" and isinstance(history[-1].get("content"), str):
        if len(history[-1]["content"]) > MAX_MESSAGE_LENGTH:
            return (
                f"That message is a bit long for me to process (over {MAX_MESSAGE_LENGTH} characters) -- "
                "could you shorten it or split it into a couple of messages?"
            )

    if today_call_count() >= DAILY_API_CALL_LIMIT:
        return (
            "Smartee has reached its usage limit for today -- please try again tomorrow, or contact a "
            "Smartee Spots coordinator directly in the meantime."
        )

    return None
