"""
app.py

Local Streamlit UI for testing the Smartee agent (agent.py) during
development. This is NOT the production website widget -- it's a fast way
to talk to Smartee and watch the tool calls happen before we build the
real embed (a Supabase Edge Function + a React chat widget on
smarteespots.com, once that's ready).

Run with:
    streamlit run app.py
"""

import uuid

import streamlit as st

import agent
import theme

st.set_page_config(page_title="Smartee Spots -- AI Coordinator (dev)", page_icon="🎓")
theme.inject_custom_css()
theme.branded_header("Smartee", "Your AI Tutoring Coordinator -- local dev build")
st.caption(
    "This is a local testing interface, not the production website widget. "
    f"Model: `{agent.MODEL}`"
)

if not __import__("os").environ.get("ANTHROPIC_API_KEY"):
    st.warning(
        "ANTHROPIC_API_KEY is not set. The tutor database will still work if you inspect it "
        "directly, but the conversation layer needs a key. Set it as an environment variable "
        "and restart the app.",
        icon="⚠️",
    )

if not __import__("os").environ.get("SMTP_APP_PASSWORD"):
    st.info(
        "SMTP_APP_PASSWORD is not set, so send_coordinator_email will save the request to the "
        "database but won't actually send an email yet. See README.md for the Gmail app password setup.",
        icon="✉️",
    )

if "history" not in st.session_state:
    st.session_state.history = []
if "conversation_id" not in st.session_state:
    st.session_state.conversation_id = uuid.uuid4().hex

# Render past turns (skip tool_use / tool_result plumbing -- just show text)
for msg in st.session_state.history:
    if msg["role"] == "user" and isinstance(msg["content"], str):
        with st.chat_message("user"):
            st.write(msg["content"])
    elif msg["role"] == "assistant":
        for block in msg["content"]:
            text = getattr(block, "text", None) if not isinstance(block, dict) else block.get("text")
            if text:
                with st.chat_message("assistant"):
                    st.write(text)

user_input = st.chat_input("Ask Smartee about tutoring...")

if user_input:
    st.session_state.history.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.write(user_input)

    with st.chat_message("assistant"):
        with st.spinner("Smartee is thinking..."):
            try:
                st.session_state.history = agent.run_turn(st.session_state.history, conversation_id=st.session_state.conversation_id)
            except agent.SmarteeError as exc:
                st.error(exc.message)
                if exc.technical_detail:
                    with st.expander("Technical detail (dev only)"):
                        st.code(exc.technical_detail)
                st.session_state.history.pop()  # drop the user turn that failed to get a reply
                st.stop()

        last = st.session_state.history[-1]
        for block in last["content"]:
            text = getattr(block, "text", None)
            if text:
                st.write(text)

with st.sidebar:
    st.subheader("Dev tools")
    if st.button("Reset conversation"):
        st.session_state.history = []
        st.session_state.conversation_id = uuid.uuid4().hex
        st.rerun()

    st.subheader("Database")
    import db_utils

    conn = db_utils.connect(agent.DB_PATH)
    n_tutors = conn.execute("SELECT COUNT(*) FROM tutors").fetchone()[0]
    n_needs = conn.execute("SELECT COUNT(*) FROM client_needs").fetchone()[0]
    n_matches = conn.execute("SELECT COUNT(*) FROM agent_matches").fetchone()[0]
    n_gaps = conn.execute("SELECT COUNT(*) FROM recruitment_gaps").fetchone()[0]
    conn.close()
    st.metric("Tutors", n_tutors)
    st.metric("Client needs", n_needs)
    st.metric("Matches recorded this session+", n_matches)
    st.metric("Recruitment gaps flagged", n_gaps)
    st.caption("To update tutor/client data: edit the workbook, then re-run `python migrate_to_sqlite.py`.")