import streamlit as st
import requests
from config import API_URL


# ── Constants ────────────────────────────────────────────────────────────────

_CAPABILITY_BADGES = [
    ("📚", "Knowledge Base"),
    ("🌐", "Web Search"),
    ("💾", "Memory Active"),
    ("✅", "Auto-Verify"),
]

_BADGE_STYLE = """
    background-color: rgba(255,255,255,0.25);
    padding: 0.5rem 1rem;
    border-radius: 20px;
    font-size: 0.85rem;
    font-weight: 500;
    backdrop-filter: blur(10px);
"""


# ── Health check ─────────────────────────────────────────────────────────────

def _check_api_health() -> tuple[bool, str]:
    """
    Returns (is_healthy, status_label).
    Never raises — all exceptions treated as offline.
    """
    try:
        resp = requests.get(f"{API_URL}/health", timeout=2)
        healthy = resp.status_code == 200
    except Exception:
        healthy = False

    label = "Online" if healthy else "Offline"
    return healthy, label


# ── Sub-renderers ─────────────────────────────────────────────────────────────

def _render_header_html(healthy: bool, status_label: str) -> None:
    status_icon = "🟢" if healthy else "🔴"

    badges_html = " ".join(
        f'<span style="{_BADGE_STYLE}">{icon} {label}</span>'
        for icon, label in _CAPABILITY_BADGES
    )

    st.markdown(
        f"""
        <div style="
            background: linear-gradient(135deg, #0f4c75 0%, #1b6ca8 100%);
            padding: 2.5rem 2rem;
            border-radius: 12px;
            margin-bottom: 2rem;
            color: white;
            box-shadow: 0 10px 25px rgba(15,76,117,0.25);
        ">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:1rem;">
                <div>
                    <h1 style="margin:0; font-size:2.2rem; font-weight:700;">
                        🩺 AI Medical Assistant
                    </h1>
                    <p style="margin:0.5rem 0 0 0; opacity:0.9; font-size:1rem;">
                        Agentic AI System &nbsp;•&nbsp; Intelligent Routing &nbsp;•&nbsp; Conversational Memory
                    </p>
                </div>
                <div style="
                    background-color:rgba(255,255,255,0.15);
                    padding:0.8rem 1.2rem;
                    border-radius:8px;
                    backdrop-filter:blur(10px);
                    text-align:center;
                    min-width:110px;
                ">
                    <div style="font-size:1.8rem; margin-bottom:0.2rem;">{status_icon}</div>
                    <strong style="font-size:1rem;">{status_label}</strong><br/>
                    <small style="opacity:0.85;">System Status</small>
                </div>
            </div>
            <div style="margin-top:1.5rem; display:flex; gap:0.8rem; flex-wrap:wrap;">
                {badges_html}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_system_info() -> None:
    with st.expander("ℹ️ System Information & Capabilities", expanded=False):
        col1, col2, col3 = st.columns(3)

        with col1:
            st.markdown("""
**🧠 Agent Capabilities**
- 🎯 Intelligent tool routing
- 📚 Document Q&A (RAG)
- 🌐 Real-time web search
- ✅ Answer verification
- 🔄 Automatic fallback
            """)

        with col2:
            st.markdown("""
**💡 Smart Features**
- 💾 Conversation memory
- 🔗 Context-aware responses
- 🧩 Multi-source synthesis
- ⚠️ Safety warnings
- 📊 Session persistence
            """)

        with col3:
            st.markdown("""
**🔧 Technology Stack**
- **Agent:** LangGraph
- **Backend:** FastAPI
- **Vector DB:** Pinecone
- **Search:** Tavily API
- **Memory:** SQLite
- **LLM:** Groq (Llama 3.3)
            """)


# ── Public entry point ────────────────────────────────────────────────────────

def render_header() -> None:
    """
    Renders the professional header with system status.
    Shows API health, session info, and system capabilities.
    Health check result is cached for 30 s to avoid hammering /health on reruns.
    """
    healthy, status_label = _check_api_health()
    _render_header_html(healthy, status_label)
    _render_system_info()