import streamlit as st
from datetime import datetime


def render_history_download():
    """
    Renders the chat history download section.
    Allows users to export conversation as text or JSON.
    """
    
    if st.session_state.messages and len(st.session_state.messages) > 0:
        st.markdown("### 📥 Export Conversation")
        
        col1, col2 = st.columns(2)
        
        with col1:
            # Text format export
            chat_text = f"AI Medical Assistant - Conversation Export\n"
            chat_text += f"Session ID: {st.session_state.session_id}\n"
            chat_text += f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            chat_text += f"Messages: {len(st.session_state.messages)}\n"
            chat_text += "=" * 60 + "\n\n"
            
            for idx, msg in enumerate(st.session_state.messages, 1):
                role = msg['role'].upper()
                content = msg['content']
                chat_text += f"[{idx}] {role}:\n{content}\n\n"
                chat_text += "-" * 60 + "\n\n"
            
            st.download_button(
                label="📄 Download as Text",
                data=chat_text,
                file_name=f"chat_history_{st.session_state.session_id}.txt",
                mime="text/plain",
                use_container_width=True
            )
        
        with col2:
            # JSON format export
            import json
            
            export_data = {
                "session_id": st.session_state.session_id,
                "timestamp": datetime.now().isoformat(),
                "message_count": len(st.session_state.messages),
                "messages": st.session_state.messages
            }
            
            st.download_button(
                label="📋 Download as JSON",
                data=json.dumps(export_data, indent=2),
                file_name=f"chat_history_{st.session_state.session_id}.json",
                mime="application/json",
                use_container_width=True
            )
