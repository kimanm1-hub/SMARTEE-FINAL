"""
theme.py

Visual polish for the three local Streamlit apps (app.py,
coordinator_dashboard.py, tutor_portal.py), on top of the base warm/
friendly color theme already set in .streamlit/config.toml.

Two layers, deliberately:
  1. .streamlit/config.toml -- Streamlit's own officially supported
     theming mechanism (primaryColor, backgroundColor, font, etc.).
     This is guaranteed stable across Streamlit versions and does the
     bulk of the work: it's what turns the default flat gray/white into
     the warm teal + coral + cream palette.
  2. This module -- a thin layer of EXTRA css on top (a friendlier
     Google Font, rounded corners and soft shadows on cards/buttons/
     metrics, a branded header) for a more distinctive look. This part
     targets Streamlit's internal `data-testid` attributes, which are
     not a public API and could in principle change in a future
     Streamlit release. If that ever happens, this CSS simply stops
     matching anything -- the app still renders correctly using just
     the config.toml theme above, it just loses this extra polish. No
     functionality depends on any of this.

Usage: call inject_custom_css() once per app, right after
st.set_page_config(), then branded_header(...) in place of a plain
st.title() call.
"""

import streamlit as st

ACCENT_TEAL = "#2A9D8F"
ACCENT_CORAL = "#E8674A"
WARM_CREAM = "#FFFBF5"
WARM_PANEL = "#FBE9E1"
WARM_TEXT = "#33302C"

_CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Nunito:wght@400;600;700;800&display=swap');

html, body, [class*="css"] {{
    font-family: 'Nunito', -apple-system, BlinkMacSystemFont, sans-serif !important;
}}

/* Rounded, friendlier buttons with a soft hover lift. */
div.stButton > button, div.stDownloadButton > button {{
    border-radius: 999px !important;
    border: 1.5px solid {ACCENT_TEAL} !important;
    font-weight: 700 !important;
    transition: transform 0.08s ease, box-shadow 0.08s ease;
}}
div.stButton > button:hover, div.stDownloadButton > button:hover {{
    transform: translateY(-1px);
    box-shadow: 0 4px 10px rgba(42, 157, 143, 0.25);
}}
div.stButton > button[kind="primary"] {{
    background-color: {ACCENT_CORAL} !important;
    border-color: {ACCENT_CORAL} !important;
    color: white !important;
}}

/* Soft cards for metrics, dataframes, and expanders instead of flat
   rectangles -- a rounded corner + a faint shadow reads as "designed"
   rather than "default." */
div[data-testid="stMetric"] {{
    background-color: white;
    border-radius: 14px;
    padding: 0.9rem 1rem;
    box-shadow: 0 1px 4px rgba(51, 48, 44, 0.08);
    border: 1px solid {WARM_PANEL};
}}
div[data-testid="stDataFrame"], div[data-testid="stExpander"] {{
    border-radius: 14px !important;
    overflow: hidden;
}}
div[data-testid="stExpander"] {{
    border: 1px solid {WARM_PANEL} !important;
}}

/* Chat bubbles (app.py) get a rounder, warmer look than the default
   square-ish Streamlit chat message. */
div[data-testid="stChatMessage"] {{
    border-radius: 16px;
    padding: 0.5rem 0.25rem;
}}

/* Sidebar gets a touch more visual separation from the main panel. */
section[data-testid="stSidebar"] {{
    border-right: 2px solid {WARM_PANEL};
}}

.smartee-header {{
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.4rem 0 1rem 0;
    margin-bottom: 0.5rem;
    border-bottom: 3px solid {ACCENT_CORAL};
}}
.smartee-header .emoji {{
    font-size: 2.1rem;
}}
.smartee-header .titles {{
    display: flex;
    flex-direction: column;
    line-height: 1.15;
}}
.smartee-header .title {{
    font-size: 1.6rem;
    font-weight: 800;
    color: {WARM_TEXT};
}}
.smartee-header .subtitle {{
    font-size: 0.95rem;
    font-weight: 600;
    color: {ACCENT_TEAL};
}}
</style>
"""


def inject_custom_css() -> None:
    """Call once per app, right after st.set_page_config()."""
    st.markdown(_CSS, unsafe_allow_html=True)


def branded_header(title: str, subtitle: str, emoji: str = "🎓") -> None:
    """A small branded banner in place of a plain st.title() -- an emoji
    mark, a bold app title, and a colored subtitle underline, consistent
    across all three apps so they visibly belong to the same product even
    though they're three separate Streamlit processes."""
    st.markdown(
        f"""
        <div class="smartee-header">
            <div class="emoji">{emoji}</div>
            <div class="titles">
                <div class="title">{title}</div>
                <div class="subtitle">{subtitle}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
