from fastapi import APIRouter, UploadFile, File, Form
from typing import List, Optional
from modules.load_vectorstore import load_vectorstore
from fastapi.responses import JSONResponse
from datetime import datetime, timezone
import uuid
from logger import logger
from agent.memory import save_upload_context


router = APIRouter()

# Allowed MIME types — must match what load_vectorstore can process
_ALLOWED_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/jpg",
    "text/plain",
    "text/csv",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",  # .docx
}

_ALLOWED_LABEL = "PDF, PNG, JPG, JPEG, TXT, CSV, DOCX"


@router.post("/")
async def upload_pdfs(
    files: List[UploadFile] = File(...),
    session_id: Optional[str] = Form(None),
):
    # ── Input validation ──────────────────────────────────────────────────────

    if not files:
        return JSONResponse(
            status_code=400,
            content={"error": "No files provided."},
        )

    # Validate file types upfront before any processing
    for file in files:
        content_type = (file.content_type or "").lower()
        if content_type not in _ALLOWED_TYPES:
            return JSONResponse(
                status_code=400,
                content={
                    "error": (
                        f"Unsupported file type '{content_type}' for '{file.filename}'. "
                        f"Allowed formats: {_ALLOWED_LABEL}."
                    )
                },
            )

    # ── Session + upload ID ───────────────────────────────────────────────────

    effective_session_id = (session_id or "").strip() or f"session_{uuid.uuid4().hex[:16]}"
    upload_id = f"upload_{uuid.uuid4().hex[:16]}"

    logger.info(
        "Upload start | session_id=%s upload_id=%s files=%d",
        effective_session_id, upload_id, len(files),
    )

    # ── Vectorstore ingestion ─────────────────────────────────────────────────

    try:
        result = load_vectorstore(files, session_id=effective_session_id, upload_id=upload_id)
    except Exception:
        logger.exception("load_vectorstore failed")
        return JSONResponse(
            status_code=500,
            content={"error": "Failed to process and index the uploaded files. Please try again."},
        )

    empty_extractions: list = result.get("empty_extractions", []) if isinstance(result, dict) else []
    indexed_files: list = result.get("indexed_files", []) if isinstance(result, dict) else []
    text_previews: list = result.get("text_previews", []) if isinstance(result, dict) else []

    logger.info(
        "Upload context rows | session_id=%s upload_id=%s indexed=%d empty=%d",
        effective_session_id, upload_id, len(indexed_files), len(empty_extractions),
    )

    # ── Persist upload context ────────────────────────────────────────────────

    for info in indexed_files:
        file_name = info.get("file_name", "")
        file_type = info.get("file_type", "")
        report_address = info.get("report_address", "")

        try:
            save_upload_context(
                session_id=effective_session_id,
                file_name=file_name,
                file_type=file_type,
                # Use UTC so timestamps are consistent across environments
                upload_timestamp=datetime.now(timezone.utc).isoformat(),
                extracted_summary=f"Uploaded {file_name} ({file_type}) for report analysis context.",
                status="indexed",
                upload_id=upload_id,
                report_address=report_address,
            )
        except Exception:
            # Log but don't abort — partial context is better than a 500
            logger.exception(
                "save_upload_context failed for file=%s session=%s",
                file_name, effective_session_id,
            )

    # ── Build response ────────────────────────────────────────────────────────

    response: dict = {
        "message": "Files processed and vectorstore updated",
        "session_id": effective_session_id,
        "upload_id": upload_id,
        "text_previews": text_previews,
    }

    if empty_extractions:
        response["warning"] = (
            "Some files produced no readable text. "
            "Please upload a clearer image or a text-based PDF: "
            + ", ".join(empty_extractions)
        )

    return response