from fastapi import APIRouter, Form
from fastapi.responses import JSONResponse
from typing import Optional
import uuid
import json

from logger import logger
from agent.agent_graph import run_agent_detailed

router = APIRouter()


@router.post("/ask/")
async def ask_question(
    question: str = Form(...),
    session_id: Optional[str] = Form(None),
    latest_upload_id: Optional[str] = Form(None),
    latest_file_name: Optional[str] = Form(None),
    uploaded_files_json: Optional[str] = Form(None),
    user_location: Optional[str] = Form(None),
    user_lat: Optional[str] = Form(None),
    user_lon: Optional[str] = Form(None),
):
    """
    Ask a question to the medical assistant agent.
    
    Args:
        question: User's question
        session_id: Optional session ID for conversation continuity
                    (auto-generated if not provided)
    
    Returns:
        JSON with answer and session_id
    """
    try:
        logger.info(f"User query: {question}")
        
        # Generate default session_id if not provided
        if not session_id:
            session_id = f"session_{uuid.uuid4().hex[:16]}"
            logger.info(f"Generated new session_id: {session_id}")
        else:
            logger.info(f"Using provided session_id: {session_id}")
        
        uploaded_files = []
        if uploaded_files_json:
            try:
                parsed = json.loads(uploaded_files_json)
                if isinstance(parsed, list):
                    uploaded_files = parsed
            except Exception:
                logger.warning("Invalid uploaded_files_json in ask payload")

        logger.info(
            f"Ask route dispatch | session_id={session_id} latest_upload_id={latest_upload_id or ''} "
            f"uploaded_files_count={len(uploaded_files)} latest_file_name={latest_file_name or ''}"
        )
        result = run_agent_detailed(
            query=question,
            session_id=session_id,
            request_upload_context={
                "latest_upload_id": latest_upload_id or "",
                "latest_file_name": latest_file_name or "",
                "uploaded_files": uploaded_files,
                "user_location": user_location or "",
                "user_lat": user_lat,
                "user_lon": user_lon,
            },
        )
        answer = result.get("answer", "")
        
        logger.info("Query processed successfully")
        
        return {
            "answer": answer,
        }
    
    except Exception as e:
        logger.exception("Error processing question")
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )
