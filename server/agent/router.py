"""
Router — deterministic medical query routing engine.

Routes each query to RAG, WEB, or BOTH based on:
- detected user goal (intent layer)
- active upload context (upload resolver)
- last tool output (failure avoidance)
- keyword heuristics (fallback)

All routing is heuristic-based (no LLM calls) to remain fast,
deterministic, and rate-limit-safe.
"""

import re
from typing import Dict

from logger import logger
from agent.upload_resolver import resolve_active_uploads
from agent.intent import detect_user_goal


# ---------------------------------------------------------------------------
# Compiled patterns — evaluated once at import
# ---------------------------------------------------------------------------

_YEAR_RE = re.compile(r"\b20\d{2}\b")


# ---------------------------------------------------------------------------
# Upload presence helper
# ---------------------------------------------------------------------------


def _has_active_uploads(upload_context: Dict | None) -> bool:
    """Robust upload presence check — mirrors planner._has_upload() quality.

    Checks (in priority order):
    - active_uploads.active_upload_ids  (resolver-enriched)
    - uploaded_files
    - upload_id
    - last_uploaded_file
    """
    if not upload_context:
        return False
    return bool(
        (
            isinstance(upload_context.get("active_uploads"), dict)
            and upload_context["active_uploads"].get("active_upload_ids")
        )
        or upload_context.get("uploaded_files")
        or upload_context.get("upload_id")
        or upload_context.get("last_uploaded_file")
    )


# ---------------------------------------------------------------------------
# Last-tool-output failure signals
# ---------------------------------------------------------------------------

_RAG_FAIL_SIGNALS = {"NO_DOCS_FOUND", "No useful information"}
_WEB_FAIL_SIGNALS = {"NO_WEB_RESULTS", "WEB_ERROR"}


def _check_last_tool_failure(last_tool_output: Dict | None) -> Dict[str, bool]:
    """Detect whether the previous tool execution failed.

    Returns dict with:
        rag_failed: True if last RAG produced no useful results
        web_failed: True if last WEB produced no useful results
        last_tools: list of tools used in the previous turn
    """
    result = {"rag_failed": False, "web_failed": False, "last_tools": []}
    if not last_tool_output:
        return result

    tools_used = last_tool_output.get("tools_used", [])
    result["last_tools"] = tools_used
    agg = last_tool_output.get("aggregated_result", "")

    if "RAG" in tools_used and any(sig in agg for sig in _RAG_FAIL_SIGNALS):
        result["rag_failed"] = True
    if "WEB" in tools_used and any(sig in agg for sig in _WEB_FAIL_SIGNALS):
        result["web_failed"] = True

    return result


# ---------------------------------------------------------------------------
# Heuristic route engine
# ---------------------------------------------------------------------------


def _heuristic_route(query: str, upload_context: Dict | None = None) -> str:
    """Keyword-based fallback routing when goal-level routing is insufficient.

    Fix #5: uses regex year detection instead of hardcoded years.
    Fix #6: uses robust upload presence detection.
    Fix #7: report follow-ups with uploads strongly prefer RAG.
    """
    q = query.lower()

    # --- Web freshness keywords ---
    web_keywords = [
        "latest",
        "recent",
        "current",
        "today",
        "news",
        "update",
        "guideline",
        "breakthrough",
    ]
    rag_keywords = ["document", "pdf", "uploaded", "chapter", "section", "report", "my file"]
    report_reference_keywords = [
        "this report",
        "elaborate this",
        "explain in detail",
        "what does this mean",
        "summarize this",
        "are these values normal",
        "explain abnormalities",
        "both files",
        "both reports",
        "all files",
        "all reports",
        "compare both",
        "summarize both",
        "elaborate both",
        "this",
        "these values",
        "the report",
    ]

    # Fix #5: regex year detection replaces hardcoded "2025"/"2026"
    has_year = bool(_YEAR_RE.search(q))
    has_web = has_year or any(keyword in q for keyword in web_keywords)
    has_rag = any(keyword in q for keyword in rag_keywords)
    has_report_ref = any(keyword in q for keyword in report_reference_keywords)

    # Fix #6: robust upload presence
    has_uploads = _has_active_uploads(upload_context)
    uploads = upload_context.get("uploaded_files", []) if upload_context else []

    plural_report_intent = any(
        p in q
        for p in [
            "both files",
            "both reports",
            "all files",
            "all reports",
            "compare both",
            "summarize both",
            "elaborate both",
        ]
    )
    explicit_web_need = any(k in q for k in ["latest", "recent", "guideline", "studies", "new treatment"])

    # --- Fix #7: report follow-ups with uploads strongly prefer RAG ---
    if plural_report_intent and len(uploads) >= 2 and not explicit_web_need:
        logger.info("Router heuristic | route=RAG reason=plural_report_intent")
        return "RAG"

    if has_report_ref and has_uploads and not explicit_web_need:
        logger.info("Router heuristic | route=RAG reason=report_reference_with_upload")
        return "RAG"

    if has_web and has_rag:
        return "BOTH"
    if has_web:
        return "WEB"
    return "RAG"


# ---------------------------------------------------------------------------
# Public API — signature unchanged
# ---------------------------------------------------------------------------


def route_query(
    query: str,
    memory: list,
    upload_context: Dict | None = None,
    last_tool_output: Dict | None = None,
) -> str:
    """
    Route to one of: RAG, WEB, BOTH based on query + memory.

    Deterministic — no LLM calls.
    """
    # --- Resolve active uploads ---
    active_uploads = resolve_active_uploads(query, upload_context or {}, memory)
    active_ids = active_uploads.get("active_upload_ids", [])
    active_count = active_uploads.get("uploaded_files_count", 0)
    logger.info(
        f"Router upload resolution | uploaded_files_count={active_count} "
        f"active_upload_ids={active_ids}"
    )

    # --- Build enriched context (Fix #1) ---
    router_context = {
        **(upload_context or {}),
        "active_uploads": active_uploads,
    }

    has_uploads = _has_active_uploads(router_context)

    # --- Detect goal ---
    goal = detect_user_goal(query, memory, upload_context or {})

    # --- Check last tool failure (Fix #3) ---
    failure = _check_last_tool_failure(last_tool_output)
    used_last_tool = bool(last_tool_output)

    # ---------------------------------------------------------------
    # Goal-based deterministic routing
    # ---------------------------------------------------------------

    route: str | None = None
    reason = "default"

    # --- GENERAL_MEDICAL_KNOWLEDGE (Fix #4) ---
    if goal == "GENERAL_MEDICAL_KNOWLEDGE":
        q_lower = query.lower()
        has_recency = bool(_YEAR_RE.search(q_lower)) or any(
            k in q_lower for k in ["latest", "recent", "current", "new treatment", "guideline"]
        )
        if has_recency and has_uploads:
            route = "BOTH"
            reason = "general_knowledge_recency_plus_uploads"
        elif has_recency:
            route = "WEB"
            reason = "general_knowledge_recency"
        elif has_uploads:
            route = "RAG"
            reason = "general_knowledge_with_uploads"
        else:
            route = "WEB"
            reason = "general_knowledge_default"

    # --- COMPARE / EXPLAIN with active uploads -> RAG ---
    elif goal in {"COMPARE", "EXPLAIN"} and active_ids:
        route = "RAG"
        reason = "upload_scoped_goal"

    # --- FOLLOW_UP (Fix #2) ---
    elif goal == "FOLLOW_UP":
        if active_ids:
            route = "RAG"
            reason = "follow_up_with_uploads"
        elif failure["last_tools"]:
            # Preserve previous route continuity
            last_tools = failure["last_tools"]
            if "WEB" in last_tools and "RAG" in last_tools:
                route = "BOTH"
                reason = "follow_up_continuity_both"
            elif "WEB" in last_tools:
                route = "WEB"
                reason = "follow_up_continuity_web"
            elif "RAG" in last_tools:
                route = "RAG"
                reason = "follow_up_continuity_rag"
            else:
                route = "WEB"
                reason = "follow_up_no_active_uploads"
        else:
            route = "WEB"
            reason = "follow_up_general_conversational"

    # --- ADVISE / ACTION / RISK / LIFESTYLE / SPECIALIST ---
    elif goal in {"ADVISE", "ACTION_NEXT_STEP", "RISK_ASSESSMENT", "LIFESTYLE", "SPECIALIST_GUIDANCE"}:
        if active_ids:
            route = "BOTH"
            reason = "guidance_with_uploads"
        else:
            route = "WEB"
            reason = "guidance_no_uploads"

    # --- Fallback to heuristic ---
    if route is None:
        route = _heuristic_route(query, upload_context=router_context)
        reason = "heuristic_fallback"

    # --- Fix #3: failure avoidance override ---
    if failure["rag_failed"] and route == "RAG" and not active_ids:
        route = "WEB"
        reason = "failure_avoidance_rag_failed"
    elif failure["web_failed"] and route == "WEB" and has_uploads:
        route = "RAG"
        reason = "failure_avoidance_web_failed"
    elif failure["rag_failed"] and failure["web_failed"]:
        # Both failed — keep whichever the goal prefers; no perfect option
        reason = "failure_avoidance_both_failed_keeping_goal_default"

    # --- Fix #8: structured reason logging ---
    logger.info(
        f"Router selected {route} | reason={reason} goal={goal} "
        f"used_last_tool_output={used_last_tool} active_upload_count={active_count}"
    )
    return route
