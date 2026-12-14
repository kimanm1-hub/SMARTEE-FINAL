"""
conv_log.py

A real transcript of every Smartee conversation -- until now the only
record of what Smartee actually said to a parent was whatever screenshot
someone happened to take. This makes every conversation reviewable: a
coordinator can check what a parent was actually told, spot-check quality,
or investigate a dispute, without relying on anyone's memory.

Deterministic, no LLM involved -- agent.py just calls log_turn() as it
goes; nothing here decides what gets said, only records it.
"""

import os
import sqlite3

import db_utils
from pathlib import Path

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))


def _connect():
    return db_utils.connect(DB_PATH)


def log_turn(conversation_id: str, turn_index: int, role: str, content: str, tool_name: str = None) -> None:
    """role: 'parent', 'smartee', 'tool_call', or 'tool_result'. Best-effort
    -- logging failures are swallowed by the caller (agent.py) so a logging
    problem can never break a real conversation."""
    conn = _connect()
    try:
        conn.execute(
            """INSERT INTO conversation_log (conversation_id, turn_index, role, tool_name, content)
               VALUES (?, ?, ?, ?, ?)""",
            (conversation_id, turn_index, role, tool_name, content),
        )
        conn.commit()
    finally:
        conn.close()


def link_need(conversation_id: str, need_id: str) -> None:
    """Ties a conversation to a request it created, so a coordinator
    looking at a pending request can jump straight to its transcript."""
    conn = _connect()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO conversation_needs (conversation_id, need_id) VALUES (?, ?)",
            (conversation_id, need_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_conversation(conversation_id: str) -> list:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM conversation_log WHERE conversation_id = ? ORDER BY turn_index, log_id",
            (conversation_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def needs_for_conversation(conversation_id: str) -> list:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT need_id FROM conversation_needs WHERE conversation_id = ?", (conversation_id,)
        ).fetchall()
        return [r["need_id"] for r in rows]
    finally:
        conn.close()


def is_need_linked(conversation_id: str, need_id: str) -> bool:
    """Server-side identity check for destructive/sensitive tools
    (cancel_client_need, update_client_need): a need_id only counts as
    "this parent's own request" if it was EITHER created in this same
    conversation, OR surfaced by a real phone/email lookup via
    get_request_status earlier in this same conversation (agent.py links
    both cases). Without this, the only thing stopping someone from
    cancelling or editing a request they merely know/guessed the ID of
    would be the system prompt telling Claude to check first -- a
    convention the model follows, not something enforced here. If either
    argument is missing, this returns False rather than guessing."""
    if not conversation_id or not need_id:
        return False
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT 1 FROM conversation_needs WHERE conversation_id = ? AND need_id = ?",
            (conversation_id, need_id),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def conversation_for_need(need_id: str):
    """The reverse lookup -- given a request, find the conversation that
    created it, if any (older/demo requests seeded from the workbook won't
    have one)."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT conversation_id FROM conversation_needs WHERE need_id = ? LIMIT 1", (need_id,)
        ).fetchone()
        return row["conversation_id"] if row else None
    finally:
        conn.close()


def list_conversations(limit: int = 100) -> list:
    """Newest first. One row per conversation, with a short preview of the
    first thing the parent said, so a coordinator can scan the list
    without opening every transcript."""
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT
                conversation_id,
                MIN(created_at) AS started_at,
                MAX(created_at) AS last_activity_at,
                COUNT(*) AS turn_count
            FROM conversation_log
            GROUP BY conversation_id
            ORDER BY last_activity_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            preview = conn.execute(
                "SELECT content FROM conversation_log WHERE conversation_id = ? AND role = 'parent' "
                "ORDER BY turn_index, log_id LIMIT 1",
                (d["conversation_id"],),
            ).fetchone()
            d["preview"] = (preview["content"][:80] + "...") if preview and len(preview["content"]) > 80 else (preview["content"] if preview else "")
            need_ids = [row["need_id"] for row in conn.execute(
                "SELECT need_id FROM conversation_needs WHERE conversation_id = ?", (d["conversation_id"],)
            ).fetchall()]
            d["need_ids"] = ", ".join(need_ids) if need_ids else None
            out.append(d)
        return out
    finally:
        conn.close()
