import uuid
import streamlit as st

from components.history_download import render_history_download
from components.chatUI import render_chat
from components.sidebar import render_sidebar
from components.header import render_header

# ============================================================================
# PAGE CONFIG
# Must be the first Streamlit command in the script.
# If this app is extended into a multi-page structure, do NOT import this
# module from other pages — each page must call st.set_page_config() itself.
# ============================================================================
st.set_page_config(
    page_title="AI Medical Assistant",
    page_icon="🩺",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ============================================================================
# SESSION INITIALIZATION
# Canonical location for all session-state defaults.
# Do NOT duplicate these in render_sidebar or any child component.
#
# session_id is generated lazily (inside the `if` guard) so that each new
# browser session receives a unique ID rather than sharing the one that was
# created when the module was first imported by the server process.
# ============================================================================
if "session_id" not in st.session_state:
    st.session_state.session_id = f"session_{uuid.uuid4().hex[:16]}"

_SESSION_DEFAULTS: dict = {
    "messages":         [],
    "uploaded_docs":    [],
    "uploaded_files":   [],
    "latest_upload_id": "",
    "latest_file_name": "",
    "upload_success":   False,
    "user_location":    "",
    "user_lat":         None,
    "user_lon":         None,
}

for _key, _default in _SESSION_DEFAULTS.items():
    if _key not in st.session_state:
        st.session_state[_key] = _default

# ============================================================================
# GPS QUERY PARAM INGESTION
# st.query_params replaces the removed st.experimental_get_query_params().
# Expects ?gps_lat=<float>&gps_lon=<float> appended by the browser GPS widget.
#
# st.query_params.get() returns a list in Streamlit >= 1.30 when a param
# appears multiple times, and a plain string when it appears once.
# We normalise to string with _first_param() before casting to float.
# ============================================================================
def _first_param(value) -> str:
    """Return the first element if value is a list, otherwise the value itself."""
    if isinstance(value, list):
        return value[0] if value else ""
    return str(value) if value is not None else ""


try:
    raw_lat = _first_param(st.query_params.get("gps_lat"))
    raw_lon = _first_param(st.query_params.get("gps_lon"))
    if raw_lat and raw_lon:
        st.session_state.user_lat = float(raw_lat)
        st.session_state.user_lon = float(raw_lon)
except (ValueError, AttributeError):
    pass  # Malformed or missing params — location stays None

# ============================================================================
# CUSTOM CSS
# Targets specific selectors only — no nuclear `* { color }` override so
# that Streamlit's built-in coloured widgets (alerts, progress bars, charts)
# continue to render correctly.
#
# NOTE: Selectors using [data-testid="..."] rely on Streamlit internals and
# may break on major Streamlit version upgrades. Tested against Streamlit 1.x.
# ============================================================================
st.markdown("""
    <style>
    /* ── Layout ─────────────────────────────────────────────────── */
    .main {
        padding-top: 1.5rem;
        background-color: #ffffff;
    }

    .block-container {
        max-width: 1200px;
        padding-top: 2rem;
        padding-bottom: 2rem;
        background-color: #ffffff;
    }

    /* ── Typography ──────────────────────────────────────────────── */
    body, p, div, span,
    h1, h2, h3, h4, h5, h6 {
        color: #111827;
    }

    .markdown-text-container {
        color: #111827;
    }

    /* ── Chat messages ───────────────────────────────────────────── */
    .stChatMessage {
        padding: 1.5rem;
        margin: 1rem 0;
        border-radius: 8px;
        background-color: #ffffff;
        border: 2px solid #000000;
    }

    /* Streamlit data-testid attributes are internal — verify on upgrade */
    .stChatMessage[data-testid="user-message"] {
        background-color: #ffffff;
        border: 2px solid #000000;
    }

    .stChatMessage[data-testid="assistant-message"] {
        background-color: #f5f5f5;
        border: 3px solid #000000;
    }

    .stChatMessage p,
    .stChatMessage div,
    .stChatMessage span,
    .stChatMessage strong {
        color: #111827;
        font-size: 1.1rem;
        line-height: 1.8;
    }

    /* ── Chat input ──────────────────────────────────────────────── */
    .stChatInput {
        border-radius: 10px;
        border: 2px solid #000000;
    }

    .stChatInput input {
        color: #111827;
        background-color: #ffffff;
        font-size: 1.1rem;
    }

    .stChatInput:focus-within {
        border-color: #000000;
    }

    /* ── Buttons ─────────────────────────────────────────────────── */
    .stButton > button {
        border-radius: 8px;
        font-weight: 600;
        color: #000000;
        background-color: #ffffff;
        border: 2px solid #000000;
        transition: background-color 0.2s ease, border-color 0.2s ease;
    }

    .stButton > button:hover {
        background-color: #f0f0f0;
    }

    /* ── File uploader ───────────────────────────────────────────── */
    .stFileUploader {
        border: 2px solid #000000;
        border-radius: 10px;
        padding: 1rem;
        background-color: #ffffff;
    }

    /* ── Sidebar ─────────────────────────────────────────────────── */
    [data-testid="stSidebar"] {
        background-color: #ffffff;
    }

    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] div,
    [data-testid="stSidebar"] span,
    [data-testid="stSidebar"] h1,
    [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3,
    [data-testid="stSidebar"] label {
        color: #111827;
    }

    /* ── Status widget ───────────────────────────────────────────── */
    .stStatus p,
    .stStatus div,
    .stStatus span {
        color: #111827;
        font-size: 1rem;
    }

    /* ── Branding
         Hidden for clean embedded/white-label appearance.
         Remove these rules if the Streamlit "Report a bug" menu is needed. */
    #MainMenu { visibility: hidden; }
    footer    { visibility: hidden; }
    </style>
""", unsafe_allow_html=True)

# ============================================================================
# LAYOUT
# ============================================================================

render_header()

render_sidebar()

render_chat()

# Only show the download button when there is conversation history to export
if st.session_state.messages:
    st.markdown("---")
    render_history_download()