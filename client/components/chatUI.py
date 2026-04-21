import streamlit as st
from datetime import datetime
from utils.api import ask_question


# ── Tool metadata ────────────────────────────────────────────────────────────

TOOL_META = {
    "RAG":    {"icon": "📚", "label": "Knowledge Base"},
    "WEB":    {"icon": "🌐", "label": "Web Search"},
    "HYBRID": {"icon": "🔄", "label": "Hybrid Search"},
}

WELCOME_HTML = """
<div style="
    background: linear-gradient(135deg, #e0f2fe 0%, #f0fdf4 100%);
    padding: 2rem;
    border-radius: 12px;
    border: 1px solid #bae6fd;
    text-align: center;
    margin: 2rem 0;
">
    <h3 style="color: #0369a1; margin-bottom: 1rem;">👋 Welcome to AI Medical Assistant!</h3>
    <p style="color: #475569; margin-bottom: 1.5rem;">
        Ask me medical questions and I'll help you using intelligent tool routing:
    </p>
    <div style="display:flex; gap:1rem; justify-content:center; flex-wrap:wrap; margin-bottom:1.5rem;">
        <div style="background:#dbeafe; padding:0.8rem 1.2rem; border-radius:8px; flex:1; min-width:180px;">
            <div style="font-size:1.5rem;">📚</div>
            <strong style="color:#1e40af;">Knowledge Base</strong><br/>
            <small style="color:#64748b;">Stored medical docs</small>
        </div>
        <div style="background:#fef3c7; padding:0.8rem 1.2rem; border-radius:8px; flex:1; min-width:180px;">
            <div style="font-size:1.5rem;">🌐</div>
            <strong style="color:#92400e;">Web Search</strong><br/>
            <small style="color:#64748b;">Latest information</small>
        </div>
        <div style="background:#e9d5ff; padding:0.8rem 1.2rem; border-radius:8px; flex:1; min-width:180px;">
            <div style="font-size:1.5rem;">💾</div>
            <strong style="color:#6b21a8;">Memory</strong><br/>
            <small style="color:#64748b;">Follow-up context</small>
        </div>
    </div>
    <p style="color:#94a3b8; font-size:0.9rem;">
        <strong>Try asking:</strong> "What is diabetes?" • "Latest COVID treatments" • "What are its symptoms?"
    </p>
</div>
"""


# ── Helpers ──────────────────────────────────────────────────────────────────

def _tool_badge(metadata: dict) -> None:
    """Render a tool-used badge and timestamp below a message."""
    tool_key = metadata.get("tool", "")
    meta = TOOL_META.get(tool_key)
    if not meta:
        return

    timestamp = metadata.get("timestamp", "")
    st.markdown(
        f"""
        <div style="margin-top:0.5rem;">
            <span style="
                background-color:#ffffff;
                color:#000000;
                padding:0.4rem 1rem;
                border-radius:20px;
                font-size:0.9rem;
                font-weight:700;
                border:2px solid #000000;
            ">{meta['icon']} {meta['label']}</span>
            <span style="font-size:0.85rem; color:#374151; margin-left:0.8rem; font-weight:600;">
                {timestamp}
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _append_message(role: str, content: str, metadata: dict | None = None) -> None:
    st.session_state.messages.append({
        "role": role,
        "content": content,
        "metadata": metadata or {},
    })


def _avatar(role: str) -> str:
    return "👤" if role == "user" else "🩺"


# ── Main renderer ────────────────────────────────────────────────────────────

def render_chat() -> None:
    """
    Renders the main chat interface with agent status visibility.
    Shows conversation history, handles user input, and displays agent actions.
    """

    # Guard: session_id must exist before any API call
    if "session_id" not in st.session_state:
        st.error("Session not initialised. Please refresh the page.")
        return

    if "messages" not in st.session_state:
        st.session_state.messages = []

    st.markdown("### 💬 Conversation")

    # ── Render history ────────────────────────────────────────────────────────
    with st.container():
        for msg in st.session_state.messages:
            role = msg["role"]
            with st.chat_message(role, avatar=_avatar(role)):
                st.markdown(msg["content"])
                if msg.get("metadata"):
                    _tool_badge(msg["metadata"])

    # ── Welcome card (shown only when history is empty) ───────────────────────
    if not st.session_state.messages:
        st.markdown(WELCOME_HTML, unsafe_allow_html=True)

    # ── Input ─────────────────────────────────────────────────────────────────
    user_input = st.chat_input("💭 Ask a medical question...", key="chat_input")

    if not user_input:
        return

    # Notify user that prior context is being used
    if st.session_state.messages:
        st.toast("💾 Continuing conversation using memory...", icon="💾")

    # Persist and display user message
    _append_message("user", user_input)
    with st.chat_message("user", avatar="👤"):
        st.markdown(user_input)

    # ── Agent response ────────────────────────────────────────────────────────
    with st.chat_message("assistant", avatar="🩺"):
        with st.status("🧠 Agent Processing...", expanded=True) as status:
            try:
                response = ask_question(
                    question=user_input,
                    session_id=st.session_state.session_id,
                    latest_upload_id=st.session_state.get("latest_upload_id", ""),
                    latest_file_name=st.session_state.get("latest_file_name", ""),
                    uploaded_files=st.session_state.get("uploaded_files", []),
                    user_location=st.session_state.get("user_location", ""),
                    user_lat=st.session_state.get("user_lat"),
                    user_lon=st.session_state.get("user_lon"),
                )

                if response.status_code == 200:
                    data = response.json()
                    answer = data.get("answer", "No answer returned.")

                    # Determine which tool was used (backend may return this)
                    tool_used = data.get("tool", "RAG")
                    if tool_used not in TOOL_META:
                        tool_used = "RAG"

                    status.update(
                        label="✅ Response Ready!",
                        state="complete",
                        expanded=False,
                    )
                    st.markdown(answer)

                    _append_message(
                        "assistant",
                        answer,
                        metadata={
                            "tool": tool_used,
                            "timestamp": datetime.now().strftime("%H:%M:%S"),
                        },
                    )

                else:
                    # Non-200 — show status code only, not raw error body
                    status.update(label="❌ Error", state="error", expanded=True)
                    st.error("⚠️ Something went wrong. Please try again.")
                    st.caption(f"Status code: {response.status_code}")

                    _append_message(
                        "assistant",
                        "⚠️ I encountered an error processing your request. Please try again.",
                    )

            except Exception:
                # Log to console; never expose raw exception to the user
                status.update(
                    label="❌ Connection Error",
                    state="error",
                    expanded=True,
                )
                st.error(
                    "⚠️ Could not connect to the backend. "
                    "Please ensure the server is running."
                )

                _append_message(
                    "assistant",
                    "⚠️ Connection error. Please ensure the backend server is running.",
                )

    st.rerun()
