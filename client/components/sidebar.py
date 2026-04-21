import uuid
import streamlit as st
import streamlit.components.v1 as components
from utils.api import upload_pdfs_api


# ── Constants ────────────────────────────────────────────────────────────────

_ALLOWED_TYPES = ["pdf", "png", "jpg", "jpeg", "docx", "txt", "csv"]

_FILE_TYPE_ICONS = {
    "pdf": "📕", "png": "🖼️", "jpg": "🖼️", "jpeg": "🖼️",
    "docx": "📝", "txt": "📝", "csv": "📊",
}

# ── Helpers ───────────────────────────────────────────────────────────────────

def _detect_file_type(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else "unknown"


def _file_icon(filename: str) -> str:
    return _FILE_TYPE_ICONS.get(_detect_file_type(filename), "📄")


def _ensure_session_defaults() -> None:
    """
    Initialise all required session_state keys if missing.
    session_id is generated lazily here so each browser session gets a
    unique ID rather than the one created at module-import time.
    """
    if "session_id" not in st.session_state:
        st.session_state.session_id = f"session_{uuid.uuid4().hex[:16]}"

    defaults = {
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
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


# ── Section renderers ─────────────────────────────────────────────────────────

def _render_session_info() -> None:
    st.markdown("### 🔑 Session Information")

    total     = len(st.session_state.messages)
    doc_count = len(st.session_state.uploaded_docs)

    st.markdown(
        f"""
        <div style="
            background:#f0f9ff;
            padding:1.2rem;
            border-radius:10px;
            border:1px solid #bae6fd;
            margin-bottom:1rem;
        ">
            <div style="margin-bottom:0.8rem;">
                <strong style="color:#0369a1;">Session ID:</strong><br/>
                <code style="font-size:0.7rem; background:#e0f2fe; padding:0.3rem 0.5rem;
                             border-radius:4px; color:#0c4a6e;">
                    {st.session_state.session_id}
                </code>
            </div>
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:0.8rem; margin-top:1rem;">
                <div style="text-align:center; background:white; padding:0.8rem; border-radius:8px;
                            border:1px solid #e0f2fe;">
                    <div style="font-size:1.5rem;">💬</div>
                    <strong style="font-size:1.2rem; color:#0369a1;">{total}</strong><br/>
                    <small style="color:#94a3b8;">Messages</small>
                </div>
                <div style="text-align:center; background:white; padding:0.8rem; border-radius:8px;
                            border:1px solid #e0f2fe;">
                    <div style="font-size:1.5rem;">📄</div>
                    <strong style="font-size:1.2rem; color:#0369a1;">{doc_count}</strong><br/>
                    <small style="color:#94a3b8;">Documents</small>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    col1, col2 = st.columns(2)
    with col1:
        if st.button("🔄 New Session", use_container_width=True, type="secondary"):
            st.session_state.session_id     = f"session_{uuid.uuid4().hex[:16]}"
            st.session_state.messages       = []
            st.session_state.uploaded_docs  = []
            st.session_state.uploaded_files = []
            st.session_state.latest_upload_id = ""
            st.session_state.latest_file_name = ""
            st.session_state.user_location  = ""
            st.session_state.user_lat       = None
            st.session_state.user_lon       = None
            st.toast("✨ New session started!", icon="🔄")
            st.rerun()

    with col2:
        if st.button("🗑️ Clear Chat", use_container_width=True, type="secondary"):
            st.session_state.messages = []
            st.toast("🧹 Chat cleared!", icon="✅")
            st.rerun()


def _render_upload_section() -> None:
    st.markdown("### 📁 Document Management")

    # Fix 4: updated hint lists every supported format so users know
    # image uploads (PNG / JPG / JPEG) are accepted for OCR.
    st.markdown(
        """
        <div style="
            background:#f0fdf4;
            padding:1rem;
            border-radius:8px;
            margin-bottom:1rem;
            border:1px dashed #86efac;
        ">
            <p style="margin:0; font-size:0.9rem; color:#166534; text-align:center;">
                📚 Upload your report to enable <strong>Knowledge Base</strong> answers<br/>
                <small style="color:#4ade80;">
                    Supported: PDF &middot; PNG &middot; JPG &middot; JPEG &middot; DOCX &middot; TXT &middot; CSV
                </small>
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    uploaded_files = st.file_uploader(
        "Upload Medical Document",
        type=_ALLOWED_TYPES,
        accept_multiple_files=True,
        key="medical_doc_uploader",
        label_visibility="collapsed",
    )

    if not uploaded_files:
        return

    st.markdown(
        f"""
        <div style="background:#dbeafe; padding:0.6rem; border-radius:6px;
                    text-align:center; margin:0.5rem 0;">
            <span style="color:#1e40af; font-weight:500;">
                📄 {len(uploaded_files)} file(s) selected
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    for file in uploaded_files:
        icon = _file_icon(file.name)
        ext  = _detect_file_type(file.name)
        st.caption(f"{icon} {file.name}  |  type: {ext}")

    if not st.button("⬆️ Upload to Database", use_container_width=True, type="primary"):
        return

    with st.spinner("🔄 Uploading and indexing documents..."):
        try:
            response = upload_pdfs_api(uploaded_files, st.session_state.session_id)

            if response.status_code == 200:
                # Parse payload safely
                try:
                    payload = response.json()
                except Exception:
                    payload = {}

                # Update session ID if backend returned one
                returned_session_id = payload.get("session_id")
                if returned_session_id:
                    st.session_state.session_id = returned_session_id

                # Track upload context
                returned_upload_id = payload.get("upload_id", "")
                if returned_upload_id:
                    st.session_state.latest_upload_id = returned_upload_id
                    st.session_state.latest_file_name = uploaded_files[-1].name

                    existing_keys = {
                        (str(f.get("upload_id", "")), str(f.get("file_name", "")))
                        for f in st.session_state.uploaded_files
                        if isinstance(f, dict)
                    }
                    for file in uploaded_files:
                        key = (returned_upload_id, file.name)
                        if key not in existing_keys:
                            st.session_state.uploaded_files.append({
                                "upload_id": returned_upload_id,
                                "file_name": file.name,
                                "file_type": _detect_file_type(file.name),
                            })
                            existing_keys.add(key)

                # Track doc names (deduplicated)
                for file in uploaded_files:
                    if file.name not in st.session_state.uploaded_docs:
                        st.session_state.uploaded_docs.append(file.name)

                st.session_state.upload_success = True

                warning = payload.get("warning")
                if warning:
                    st.warning(warning)

                previews = payload.get("text_previews", [])
                if previews:
                    st.markdown("**Extracted text preview:**")
                    for item in previews:
                        preview_text = str(item.get("preview", "") or "")
                        file_name    = str(item.get("file_name", "") or "").strip()
                        if file_name:
                            st.caption(f"📄 {file_name}")
                        if preview_text:
                            st.code(preview_text, language="text")

                st.success(f"✅ Successfully uploaded {len(uploaded_files)} document(s)!")
                st.toast("🎉 Documents indexed successfully!", icon="✅")
                st.balloons()

            else:
                # Don't expose raw response body — may contain internals
                st.error(f"❌ Upload failed (status {response.status_code}). Please try again.")
                st.toast("❌ Upload failed", icon="⚠️")

        except Exception:
            st.error("❌ Connection error. Please ensure the backend server is running.")
            st.toast("❌ Could not connect to server", icon="⚠️")


def _render_indexed_docs() -> None:
    if st.session_state.uploaded_docs:
        st.markdown("**📚 Indexed Documents:**")
        for doc in st.session_state.uploaded_docs:
            icon = _file_icon(doc)
            st.markdown(
                f'<div style="padding:0.3rem 0; color:#475569; font-size:0.85rem;">'
                f'{icon} <code>{doc}</code></div>',
                unsafe_allow_html=True,
            )
    else:
        st.markdown(
            """
            <div style="background:#fef3c7; padding:0.8rem; border-radius:6px;
                        text-align:center; margin-top:0.5rem;">
                <span style="color:#92400e; font-size:0.85rem;">
                    ⚠️ No documents uploaded yet
                </span>
            </div>
            """,
            unsafe_allow_html=True,
        )


def _render_settings() -> None:
    st.markdown("### ⚙️ Settings")

    show_logs = st.checkbox("Show system logs", value=False)
    if show_logs:
        st.info("Logs will appear in the backend console.")

    with st.expander("🤖 How the Agent Works", expanded=False):
        st.markdown("""
**🔄 Agentic Flow:**
1. 🧩 **Plan** — Multi-step strategy generation
2. ⚙️ **Execute** — RAG / Web tool actions
3. 🔗 **Aggregate** — Merge + deduplicate evidence
4. ✅ **Verify** — Medical response quality check
5. 🪞 **Reflect** — Retry once if incomplete
6. 💾 **Remember** — Save conversation context

---

**📄 Ingestion Intelligence:**
📕 PDF parsing · 🖼️ OCR for PNG/JPG/JPEG · 📝 DOCX/TXT extraction · 📊 CSV normalisation

---

**🎯 Retrieval Selection:**
📚 **Knowledge Base** → Medical definitions, stored info
🌐 **Web Search** → Latest news, current events
🔄 **Hybrid** → Complex or time-sensitive queries
        """)

    with st.expander("💡 Example Queries", expanded=False):
        st.markdown("""
**📚 Knowledge Base:**
- *"What is diabetes?"*
- *"Explain hypertension symptoms"*
- *"Causes of heart disease"*

**🌐 Web Search:**
- *"Latest COVID treatments 2026"*
- *"Recent FDA drug approvals"*
- *"Current WHO guidelines"*

**💬 Follow-Up:**
- *"What are its causes?"*
- *"Tell me more about that"*
- *"How is it treated?"*
        """)


def _render_location_section() -> None:
    st.markdown("### 📍 Your Location")

    user_city = st.text_input(
        "City / Area (for doctor search)",
        placeholder="e.g. Patna, Bihar",
        key="user_location_input",
        value=st.session_state.get("user_location", ""),
    )
    if user_city:
        st.session_state.user_location = user_city

    if st.session_state.get("user_lat") and st.session_state.get("user_lon"):
        st.caption(
            f"GPS detected: {st.session_state.user_lat:.5f}, "
            f"{st.session_state.user_lon:.5f}"
        )

    components.html(
        """
        <script>
        (function() {
            if (!navigator.geolocation) { return; }
            const url = new URL(window.parent.location);
            if (url.searchParams.get("gps_lat") && url.searchParams.get("gps_lon")) {
                return;
            }
            navigator.geolocation.getCurrentPosition(function(pos) {
                url.searchParams.set("gps_lat", pos.coords.latitude);
                url.searchParams.set("gps_lon", pos.coords.longitude);
                window.parent.location = url.toString();
            });
        })();
        </script>
        """,
        height=0,
    )


def _render_footer() -> None:
    st.markdown(
        """
        <div style="
            text-align:center;
            padding:1rem;
            background:#f0f9ff;
            border-radius:8px;
            margin-top:1rem;
            border:1px solid #bae6fd;
        ">
            <div style="color:#0369a1; font-weight:600; margin-bottom:0.3rem;">
                ⚡ Powered by Agentic AI
            </div>
            <div style="color:#94a3b8; font-size:0.8rem;">
                LangGraph · FastAPI · Streamlit
            </div>
            <div style="color:#cbd5e1; font-size:0.75rem; margin-top:0.3rem;">
                Version 2.0.0
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ── Public entry point ────────────────────────────────────────────────────────

def render_sidebar() -> None:
    """
    Renders the sidebar with session info, document management, and settings.
    """
    _ensure_session_defaults()

    with st.sidebar:
        _render_session_info()
        st.markdown("---")
        _render_upload_section()
        _render_indexed_docs()
        st.markdown("---")
        _render_location_section()
        st.markdown("---")
        _render_settings()
        st.markdown("---")
        _render_footer()