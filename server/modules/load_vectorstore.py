"""
Vectorstore - Document ingestion pipeline for Pinecone.
Extracts, chunks, embeds, and upserts uploaded medical documents.
"""

import os
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv
from tqdm.auto import tqdm

from pinecone import Pinecone, ServerlessSpec
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.embeddings import HuggingFaceEmbeddings
from tools.document_ingestion_tool import extract_text_from_file, extract_address_from_report
from agent.memory import get_session_state, save_session_state

from logger import logger

load_dotenv()

# ── Environment ───────────────────────────────────────────────────────────────

PINECONE_API_KEY    = os.getenv("PINECONE_API_KEY")
PINECONE_INDEX_NAME = os.getenv("PINECONE_INDEX_NAME", "medicalindex-final")

if not PINECONE_API_KEY:
    raise EnvironmentError(
        "PINECONE_API_KEY is not set. "
        "Add it to your .env file before starting the server."
    )

NAMESPACE             = "default"
UPLOAD_DIR            = "./uploaded_docs"
BATCH_SIZE            = 64
INDEX_READY_TIMEOUT_S = 120
# Image types that go through OCR — used to give more specific warning messages
_IMAGE_TYPES          = {"png", "jpg", "jpeg"}
SUPPORTED_TYPES       = {"pdf", "png", "jpg", "jpeg", "docx", "txt", "csv"}
_OCR_LOW_QUALITY_SENTINEL = "OCR quality low, please upload clearer image"

os.makedirs(UPLOAD_DIR, exist_ok=True)

# ── Module-level singletons (initialised once on server start) ────────────────
# Embedding model and Pinecone client are expensive to create.
# They must NOT be re-initialised inside load_vectorstore() on every call.

_embed_model = HuggingFaceEmbeddings(
    model_name="sentence-transformers/all-MiniLM-L6-v2"
)

_pc = Pinecone(api_key=PINECONE_API_KEY)

if PINECONE_INDEX_NAME not in [i["name"] for i in _pc.list_indexes()]:
    logger.info("Creating Pinecone index: %s", PINECONE_INDEX_NAME)
    _pc.create_index(
        name=PINECONE_INDEX_NAME,
        dimension=384,   # all-MiniLM-L6-v2 output dimension
        metric="cosine",
        spec=ServerlessSpec(cloud="aws", region="us-east-1"),
    )
    deadline = time.time() + INDEX_READY_TIMEOUT_S
    while True:
        if _pc.describe_index(PINECONE_INDEX_NAME).status["ready"]:
            break
        if time.time() > deadline:
            raise TimeoutError(
                f"Pinecone index '{PINECONE_INDEX_NAME}' did not become ready "
                f"within {INDEX_READY_TIMEOUT_S}s."
            )
        time.sleep(1)
    logger.info("Pinecone index ready: %s", PINECONE_INDEX_NAME)

_index = _pc.Index(PINECONE_INDEX_NAME)

# One splitter instance is sufficient for all calls — stateless and thread-safe.
_splitter = RecursiveCharacterTextSplitter(
    chunk_size=800,
    chunk_overlap=100,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _safe_filename(raw_name: str) -> str:
    """
    Strip directory components and reject path-traversal attempts.
    '../../etc/passwd' → 'passwd'
    Returns the basename only, never a path.
    """
    return Path(raw_name).name


def _chunk_ids(file_stem: str, upload_id: str, count: int) -> list[str]:
    """
    Generate collision-resistant chunk IDs that include the upload_id so that
    two users uploading identically-named files never overwrite each other in
    Pinecone.

    Pattern: <upload_id>-<stem>-<index>
    """
    return [f"{upload_id}-{file_stem}-{i}" for i in range(count)]


def _append_session_list(session_id: str, key: str, value) -> None:
    if not session_id:
        return
    existing = get_session_state(session_id, keys=[key]).get(key)
    if not isinstance(existing, list):
        existing = []
    existing.append(value)
    save_session_state(session_id, key, existing)


def _cleanup_file(path: Path) -> None:
    """Delete a temp file after processing. Logs but never raises on failure."""
    try:
        path.unlink(missing_ok=True)
    except Exception:
        logger.warning("Could not delete temp file: %s", path)


# ── Public API ────────────────────────────────────────────────────────────────

def load_vectorstore(
    uploaded_files,
    session_id: str = "",
    upload_id: str = "",
) -> dict:
    """
    Ingest a list of FastAPI UploadFile objects into Pinecone.

    Returns:
        {
            "success": bool,
            "empty_extractions": [filename, ...],   # files that yielded no text
            "failed_files": [filename, ...],         # files that raised exceptions
            "indexed_files": [
                {
                    "file_name": str,
                    "file_type": str,
                    "upload_id": str,
                    "report_address": str,
                },
                ...
            ],
            "upload_id": str,
            "text_previews": [{"file_name": str, "preview": str}, ...],
        }
    """
    effective_upload_id = upload_id or f"upload_{uuid.uuid4().hex[:16]}"
    file_paths:        list[tuple[str, str]] = []   # (save_path, original_filename)
    indexed_files:     list[dict]  = []
    empty_extractions: list[str]   = []
    failed_files:      list[str]   = []
    text_previews:     list[dict]  = []

    # ── Step 1: Save files to disk ────────────────────────────────────────────
    for file in uploaded_files:
        safe_name   = _safe_filename(file.filename or "unknown")
        unique_name = f"{effective_upload_id}_{safe_name}"
        save_path   = Path(UPLOAD_DIR) / unique_name
        try:
            content = file.file.read()
            if not content:
                logger.warning("Skipping empty upload: %r", file.filename)
                failed_files.append(safe_name)
                continue
            save_path.write_bytes(content)
            file_paths.append((str(save_path), safe_name))
        except Exception:
            logger.exception("Failed to save uploaded file: %r", file.filename)
            failed_files.append(safe_name)

    # ── Step 2: Extract, chunk, embed, upsert ────────────────────────────────
    for file_path_str, original_name in file_paths:
        file_path = Path(file_path_str)
        file_name = file_path.name
        file_type = file_path.suffix.lower().lstrip(".")

        if file_type not in SUPPORTED_TYPES:
            logger.warning("Skipping %r: unsupported format %r", file_name, file_type)
            _cleanup_file(file_path)
            continue

        # ── Text extraction ───────────────────────────────────────────────────
        try:
            extracted_text = extract_text_from_file(file_path_str, file_type)
        except Exception:
            logger.exception("Text extraction failed for %r", file_name)
            failed_files.append(original_name)
            _cleanup_file(file_path)
            continue
        finally:
            # Always clean up the temp file regardless of extraction outcome
            _cleanup_file(file_path)

        cleaned_text = (extracted_text or "").strip()

        if not cleaned_text or cleaned_text == _OCR_LOW_QUALITY_SENTINEL:
            if file_type in _IMAGE_TYPES:
                logger.warning(
                    "Empty or low-quality OCR for image %r. "
                    "Ensure the image is clear, well-lit, and not rotated.",
                    file_name,
                )
            else:
                logger.warning("No text extracted from %r", file_name)
            empty_extractions.append(original_name)
            _append_session_list(session_id, "ocr_failed_files", original_name)
            continue

        _append_session_list(session_id, "uploaded_documents", cleaned_text)
        text_previews.append({
            "file_name": original_name,
            "preview":   cleaned_text[:300],
        })

        # ── Address extraction (best-effort, never blocks indexing) ───────────
        try:
            report_address = extract_address_from_report(cleaned_text)
        except Exception:
            logger.warning("Address extraction failed for %r; continuing without address", file_name)
            report_address = ""

        # ── Build LangChain Document ──────────────────────────────────────────
        doc = Document(
            page_content=cleaned_text,
            metadata={
                "source":      file_path_str,
                "file_type":   file_type,
                "filename":    original_name,
                "session_id":  session_id,
                "upload_id":   effective_upload_id,
                "source_type": "uploaded_document",
                # Use UTC-consistent format; time.strftime uses local TZ — swap to utc
                "uploaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
        )

        chunks = _splitter.split_documents([doc])
        if not chunks:
            logger.warning("No chunks produced for %r; skipping", file_name)
            empty_extractions.append(original_name)
            continue

        texts     = [c.page_content for c in chunks]
        metadatas = [{**c.metadata, "text": c.page_content} for c in chunks]
        ids       = _chunk_ids(file_path.stem, effective_upload_id, len(chunks))

        logger.info("Embedding %d chunks for %r", len(texts), file_name)

        # ── Embed and upsert in batches ───────────────────────────────────────
        try:
            for i in tqdm(range(0, len(texts), BATCH_SIZE), desc=file_name):
                batch_texts = texts[i : i + BATCH_SIZE]
                batch_meta  = metadatas[i : i + BATCH_SIZE]
                batch_ids   = ids[i : i + BATCH_SIZE]

                embeddings = _embed_model.embed_documents(batch_texts)
                vectors    = list(zip(batch_ids, embeddings, batch_meta))

                _index.upsert(vectors=vectors, namespace=NAMESPACE)
        except Exception:
            logger.exception("Pinecone upsert failed for %r", file_name)
            failed_files.append(original_name)
            continue

        logger.info(
            "Indexed %r | session_id=%s upload_id=%s",
            file_name, session_id, effective_upload_id,
        )
        indexed_files.append({
            "file_name":      original_name,
            "file_type":      file_type,
            "upload_id":      effective_upload_id,
            "report_address": report_address,
        })

    return {
        "success":           bool(indexed_files),
        "empty_extractions": empty_extractions,
        "failed_files":      failed_files,
        "indexed_files":     indexed_files,
        "upload_id":         effective_upload_id,
        "text_previews":     text_previews,
    }