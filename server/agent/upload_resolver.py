"""
Upload Resolver — deterministic upload selection engine.

Resolves which uploaded files are contextually active for the current
query.  All logic is heuristic-based (no LLM calls) to remain fast,
deterministic, and rate-limit-safe.

Resolution precedence (Fix #4 — explicit documentation):
  0) No uploads           → empty
  1) Single upload        → auto-select
  2) Exact filename match → matched file(s)         (highest multi-file signal)
  3) Partial token match  → matched file(s)         (Fix #2)
  4) Plural intent        → ALL uploaded files       (compare workflows)
  5) Singular intent      → latest upload            (fallback when no plural)
  6) Upload-referential   → latest upload            (safety net)
  7) Memory continuity    → latest upload            (Fix #3)
  8) Otherwise            → empty (not upload-related)
"""

from typing import Dict, List

from logger import logger


# ---------------------------------------------------------------------------
# Keyword / marker constants
# ---------------------------------------------------------------------------

_PLURAL_MARKERS = [
    "both files",
    "both reports",
    "all files",
    "all reports",
    "compare reports",
    "compare both",
    "summarize uploaded files",
    "summarize both",
    "elaborate both",
    # Fix #6: expanded compare language
    "compare these",
    "differences",
    "both results",
    "which is worse",
    "same issue in both",
    "compare values",
    "compare reports",
]

_SINGULAR_MARKERS = [
    "this report",
    "this file",
    "latest report",
    "latest file",
    "what does this mean",
]

# Fix #1: broad pronouns separated — gated contextually
_BROAD_PRONOUNS = [
    "this",
    "mean",
]

_UPLOAD_REFERENCE_MARKERS = [
    "report",
    "file",
    "uploaded",
    "values",
    "abnormal",
    "elaborate",
    "summarize",
    "compare",
]

# Memory continuity keywords (Fix #3)
_MEMORY_UPLOAD_SIGNALS = [
    "uploaded",
    "report",
    "file",
    "compare",
    "upload",
]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _resolve_latest_upload(
    session_state: Dict,
    uploaded_files: List[Dict],
) -> Dict:
    """Normalize latest upload extraction (Fix #7).

    Priority:
    1. session_state["latest_upload"]
    2. uploaded_files[-1]
    3. upload_id + last_uploaded_file fallback dict
    """
    latest = session_state.get("latest_upload", {}) or {}
    if latest:
        return latest

    # Backward-compatible keys from existing context objects.
    if session_state.get("upload_id") or session_state.get("last_uploaded_file"):
        return {
            "upload_id": session_state.get("upload_id", ""),
            "file_name": session_state.get("last_uploaded_file", ""),
        }

    if uploaded_files:
        return uploaded_files[-1]

    return {}


def _tokenize_filename(file_name: str) -> set:
    """Extract meaningful tokens from a filename for partial matching (Fix #2).

    - lowercases
    - removes extension
    - splits on _, -, whitespace
    - drops tokens with length <= 1
    """
    name = file_name.lower()
    # Remove extension
    base = name.rsplit(".", 1)[0] if "." in name else name
    # Split on common separators
    tokens = set()
    for part in base.replace("_", " ").replace("-", " ").split():
        if len(part) > 1:
            tokens.add(part)
    return tokens


def _match_files(
    query_lower: str,
    uploaded_files: List[Dict],
) -> tuple:
    """Match uploaded files against the query (Fix #2).

    Returns:
        (exact_matches, partial_matches)

    Exact: filename or base name appears as substring of query (original logic).
    Partial: ≥1 meaningful filename token overlaps with query tokens (new).
    """
    query_tokens = set(query_lower.replace("_", " ").replace("-", " ").split())

    exact_matches = []
    partial_matches = []

    for f in uploaded_files:
        name = str(f.get("file_name", "")).lower()
        base = name.rsplit(".", 1)[0] if "." in name else name
        if not name:
            continue

        # Exact substring match (highest priority)
        if name in query_lower or (base and base in query_lower):
            exact_matches.append(f)
            continue

        # Partial token overlap
        file_tokens = _tokenize_filename(name)
        if file_tokens and file_tokens & query_tokens:
            partial_matches.append(f)

    return exact_matches, partial_matches


def _check_memory_continuity(memory: List[Dict], uploaded_files: List[Dict]) -> bool:
    """Lightweight memory continuity check (Fix #3).

    Inspects last 2–3 turns for upload-referential language or explicit
    file names.  Returns True if recent memory suggests upload context
    should be active.

    Does NOT use NLP — pure keyword/substring matching.
    """
    if not memory or not uploaded_files:
        return False

    recent = memory[-3:]  # last 2–3 turns
    file_names_lower = {
        str(f.get("file_name", "")).lower()
        for f in uploaded_files
        if f.get("file_name")
    }

    for turn in recent:
        q = str(turn.get("q") or turn.get("query") or "").lower()
        r = str(turn.get("r") or turn.get("response") or turn.get("answer") or "").lower()
        combined = q + " " + r

        # Explicit file name in recent conversation
        for fname in file_names_lower:
            base = fname.rsplit(".", 1)[0] if "." in fname else fname
            if base and base in combined:
                return True

        # Upload-referential keywords in recent turns
        if any(sig in combined for sig in _MEMORY_UPLOAD_SIGNALS):
            return True

    return False


def _is_broad_pronoun_upload_referential(
    query_lower: str,
    upload_count: int,
    has_upload_keywords: bool,
    memory_continuity: bool,
) -> bool:
    """Fix #1: gate broad pronouns so they only trigger upload resolution
    when supporting evidence exists.

    Broad pronouns ("this", "mean") count as upload-referential ONLY when:
    - uploads exist AND any of:
        - prior memory mentions uploads (memory_continuity)
        - upload-specific keywords also appear in query
        - session has exactly 1 upload
        - query length <= 6 tokens
    """
    if upload_count == 0:
        return False

    has_broad = any(m in query_lower for m in _BROAD_PRONOUNS)
    if not has_broad:
        return False

    token_count = len(query_lower.split())

    return bool(
        memory_continuity
        or has_upload_keywords
        or upload_count == 1
        or token_count <= 6
    )


def _validate_selected(files: List) -> List[Dict]:
    """Fix #5: filter out malformed / empty file entries.

    Each selected file must be dict-like and contain at least one of:
    - upload_id
    - file_name
    """
    validated = []
    for f in files:
        if not isinstance(f, dict):
            continue
        if f.get("upload_id") or f.get("file_name"):
            validated.append(f)
    return validated


# ---------------------------------------------------------------------------
# Public API — signature unchanged
# ---------------------------------------------------------------------------


def resolve_active_uploads(query: str, session_state: Dict, memory: List[Dict]) -> Dict:
    """
    Resolve active uploads for the current query.

    Resolution rules:
    1) one upload in session -> use it
    2) multiple uploads + plural intent -> use all
    3) explicit filename mention -> use matching file(s)
    4) singular/latest intent -> use latest upload
    5) safe fallback for upload-referential queries -> use latest upload
    """
    q = (query or "").lower()
    uploaded_files = list(session_state.get("uploaded_files", []) or [])
    upload_count = len(uploaded_files)

    # Fix #7: normalized latest upload resolution
    latest_upload = _resolve_latest_upload(session_state, uploaded_files)

    # --- Intent detection ---
    plural_intent = any(m in q for m in _PLURAL_MARKERS)
    singular_intent = any(m in q for m in _SINGULAR_MARKERS)
    has_upload_keywords = any(m in q for m in _UPLOAD_REFERENCE_MARKERS)

    # Fix #3: memory continuity
    memory_continuity = _check_memory_continuity(memory, uploaded_files)

    # Fix #1: gated broad pronoun detection
    broad_pronoun_referential = _is_broad_pronoun_upload_referential(
        q, upload_count, has_upload_keywords, memory_continuity,
    )

    upload_referential = has_upload_keywords or broad_pronoun_referential

    # --- File matching (Fix #2: exact + partial) ---
    exact_matches, partial_matches = _match_files(q, uploaded_files)
    matched_files = exact_matches or partial_matches
    match_source = "exact-filename" if exact_matches else ("partial-filename" if partial_matches else "")

    # ---------------------------------------------------------------
    # Selection logic
    #
    # Fix #4 — Precedence is explicit:
    #   matched_files  >  plural_intent  >  singular_intent
    #
    #   Compare workflows should prefer all files (plural).
    #   Singular is the fallback when plural is absent.
    # ---------------------------------------------------------------

    selected: List[Dict] = []
    source = "none"
    reason = "no uploads available"
    memory_used = False
    fallback_used = False

    if upload_count == 0:
        selected = []
        source = "none"
        reason = "session has no uploaded files"

    elif upload_count == 1:
        selected = [uploaded_files[0]]
        source = "single-auto"
        reason = "single upload in session"

    # Fix #4: explicit filename match has highest multi-file priority
    elif matched_files:
        selected = matched_files
        source = match_source
        reason = "query references uploaded file names"

    # Fix #4: plural intent selects ALL files (compare workflows)
    elif plural_intent:
        selected = uploaded_files
        source = "plural-all"
        reason = "plural file intent detected"

    # Fix #4: singular intent falls back to latest
    elif singular_intent:
        selected = [latest_upload] if latest_upload else [uploaded_files[-1]]
        source = "singular-latest"
        reason = "singular/latest file intent detected"

    elif upload_referential:
        # Safety fallback: if user refers to report context and uploads exist,
        # do not return empty context.
        selected = [latest_upload] if latest_upload else [uploaded_files[-1]]
        source = "fallback-latest"
        reason = "upload-referential query fallback to latest"

    # Fix #3: memory continuity fallback
    elif memory_continuity:
        selected = [latest_upload] if latest_upload else [uploaded_files[-1]]
        source = "memory-continuity"
        reason = "recent conversation references uploads"
        memory_used = True

    else:
        selected = []
        source = "none"
        reason = "query not upload-referential"

    # --- Fix #5: validate selected entries ---
    selected = _validate_selected(selected)

    active_upload_ids = [f.get("upload_id", "") for f in selected if f.get("upload_id")]
    active_files = [f.get("file_name", "") for f in selected if f.get("file_name")]

    # Safety: if upload-referential query has uploads, never keep upload set empty.
    if upload_count > 0 and upload_referential and not active_upload_ids:
        latest = latest_upload or (uploaded_files[-1] if uploaded_files else {})
        if latest:
            if latest.get("upload_id"):
                active_upload_ids = [latest.get("upload_id")]
            if latest.get("file_name"):
                active_files = [latest.get("file_name")]
            if source == "none":
                source = "safety-latest"
                reason = "upload-referential query safety fallback"
                fallback_used = True

    # --- Fix #8: improved reason logging ---
    logger.info(
        f"Upload resolver | uploaded_files_count={upload_count} plural_intent={plural_intent} "
        f"source={source} active_upload_ids={active_upload_ids} "
        f"filename_matches={len(matched_files)} memory_influence={memory_used} "
        f"fallback_used={fallback_used}"
    )

    return {
        "uploaded_files_count": upload_count,
        "plural_intent": plural_intent,
        "active_upload_ids": active_upload_ids,
        "active_files": active_files,
        "source": source,
        "reason": reason,
    }
