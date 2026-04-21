"""
Planner — deterministic medical planning engine.

Produces a step-by-step tool execution plan for the agent graph.
All planning is heuristic-based (no LLM calls) to remain fast,
deterministic, and rate-limit-safe.
"""

from typing import Dict, List

from logger import logger
from agent.router import route_query
from agent.upload_resolver import resolve_active_uploads
from agent.intent import detect_user_goal


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


# Reserved for future planner memory-aware templating
def _format_memory(memory: List[Dict], limit: int = 5) -> str:
    """
    Format recent conversation turns for prompt context.

    Supports both old and new memory key schemas:
    - q / query   for the question
    - r / response / answer   for the response
    """
    if not memory:
        return "No previous conversation."

    lines = []
    for turn in memory[-limit:]:
        q = str(turn.get("q") or turn.get("query") or "").strip()
        r = str(turn.get("r") or turn.get("response") or turn.get("answer") or "").strip()
        lines.append(f"User: {q}")
        lines.append(f"Assistant: {r[:280]}")
    return "\n".join(lines)


def _has_upload(upload_context: Dict | None) -> bool:
    """Check whether a file upload exists in the session context.

    Supports full upload context signals:
    - last_uploaded_file  (single file)
    - uploaded_files      (multi-file list)
    - upload_id           (session-level upload identifier)
    - active_uploads.active_upload_ids  (resolver-enriched scope)
    """
    if not upload_context:
        return False
    return bool(
        upload_context.get("last_uploaded_file")
        or upload_context.get("uploaded_files")
        or upload_context.get("upload_id")
        or (
            isinstance(upload_context.get("active_uploads"), dict)
            and upload_context["active_uploads"].get("active_upload_ids")
        )
    )


def _get_uploaded_files(upload_context: Dict | None) -> list:
    """Safely extract uploaded files list from context."""
    if not upload_context:
        return []
    return upload_context.get("uploaded_files", []) or []


# ---------------------------------------------------------------------------
# Fallback plan builder
# ---------------------------------------------------------------------------


def _fallback_plan(
    query: str,
    route: str,
    goal: str,
    upload_context: Dict | None = None,
) -> List[Dict[str, str]]:
    """
    Build a deterministic plan based on goal, route, and upload context.

    Each branch is documented for maintainability (Fix #8).
    """
    q = query.lower()
    has_up = _has_upload(upload_context)
    uploaded_files = _get_uploaded_files(upload_context)

    # --- DOCTOR_REFERRAL: specialized referral agent ---
    if goal == "DOCTOR_REFERRAL":
        return [{"tool": "DOCTOR_REFERRAL", "task": "USE_DOCTOR_REFERRAL_AGENT"}]

    # --- COMPARE: multi-file comparative analysis ---
    if goal == "COMPARE" and len(uploaded_files) >= 2:
        file_list = ", ".join(f.get("file_name", "") for f in uploaded_files)
        logger.info(f"Planner fallback plural intent detected | uploaded_files_count={len(uploaded_files)}")
        return [
            {
                "tool": "RAG",
                "task": (
                    f"Compare all uploaded reports ({file_list}) and explain common findings, differences, "
                    "and clinically relevant overlap in a clear comparative summary with disclaimer."
                ),
            },
        ]

    # --- EXPLAIN: uploaded report explanation (Fix #3 — less brittle) ---
    # Triggers when:
    #   - goal is EXPLAIN and upload exists
    #   - broad report-reference keywords OR short follow-up phrasing
    #   - does NOT require exact "report" keyword when upload context exists
    if goal == "EXPLAIN" and has_up:
        report_ref = any(
            k in q
            for k in [
                "this report",
                "elaborate this",
                "what does this mean",
                "summarize this",
                "these values",
                "abnormal",
                "report",
            ]
        )
        # Short follow-up phrasing that implies report explanation
        short_explain = any(
            k in q
            for k in [
                "elaborate",
                "explain this",
                "explain it",
                "summarize",
                "what does this mean",
                "interpret",
                "break down",
                "what is this",
            ]
        )
        # Ultra-short follow-ups (<=3 tokens) that imply continued report explanation
        ultra_short = (
            len(q.split()) <= 3
            and any(
                k in q
                for k in [
                    "why",
                    "more",
                    "details",
                    "and this",
                    "what else",
                    "explain more",
                ]
            )
        )
        if report_ref or short_explain or ultra_short:
            file_name = upload_context.get("last_uploaded_file", "uploaded report")
            return [
                {
                    "tool": "RAG",
                    "task": (
                        f"Explain uploaded report in one grounded response for {file_name}: include key findings, "
                        "abnormal values, simple interpretation, and concise doctor disclaimer."
                    ),
                },
            ]

    # --- ADVISE / ACTION / RISK / LIFESTYLE / SPECIALIST: goal-aligned guidance ---
    if goal in {"ADVISE", "ACTION_NEXT_STEP", "RISK_ASSESSMENT", "LIFESTYLE", "SPECIALIST_GUIDANCE"}:
        if has_up:
            return [
                {
                    "tool": "RAG",
                    "task": (
                        "Extract only the key report findings relevant to the user's decision question. "
                        f"Question: {query}"
                    ),
                },
                {
                    "tool": "WEB",
                    "task": (
                        "Provide goal-aligned medical guidance based on evidence and safety: "
                        f"goal={goal}, question={query}. Include actionable next steps."
                    ),
                },
            ]
        return [{"tool": "WEB", "task": f"Provide evidence-based guidance for: {query} (goal={goal})"}]

    # --- GENERAL_MEDICAL_KNOWLEDGE: respects route_hint + upload context (Fix #6) ---
    if goal == "GENERAL_MEDICAL_KNOWLEDGE":
        if route == "WEB":
            return [{"tool": "WEB", "task": f"Answer this general medical knowledge query: {query}"}]
        if route == "BOTH":
            return [
                {"tool": "RAG", "task": f"Retrieve relevant medical knowledge from corpus for: {query}"},
                {"tool": "WEB", "task": f"Supplement with current web evidence for: {query}"},
            ]
        # Prefer RAG when uploads exist (textbook/notes workflow)
        if has_up:
            return [{"tool": "RAG", "task": f"Answer using uploaded medical knowledge for: {query}"}]
        # Default: WEB for general queries without uploads
        return [{"tool": "WEB", "task": f"Answer this general medical knowledge query: {query}"}]

    # --- FOLLOW_UP / EXPLAIN without upload: route-based fallback ---
    if route == "WEB":
        return [{"tool": "WEB", "task": f"Find current web evidence to answer: {query}"}]
    if route == "BOTH":
        return [
            {"tool": "RAG", "task": f"Extract relevant context from uploaded knowledge for: {query}"},
            {"tool": "WEB", "task": f"Get recent web updates related to: {query}"},
        ]

    # --- Default RAG fallback ---
    return [{"tool": "RAG", "task": f"Answer using uploaded knowledge and stable medical context: {query}"}]


# ---------------------------------------------------------------------------
# Plan normalization with validation logging
# ---------------------------------------------------------------------------


def _normalize_plan(
    plan: list,
    query: str,
    route_hint: str,
    goal: str,
    upload_context: Dict | None = None,
) -> List[Dict[str, str]]:
    """
    Normalize and validate a raw plan into the output contract.

    Fix #1: uses the ORIGINAL detected goal for fallback (not hardcoded FOLLOW_UP).
    Fix #5: logs warnings for invalid/discarded steps.
    Fix #9: enforces max 3-step safety cap.
    """
    if not isinstance(plan, list) or not plan:
        logger.warning(f"Plan normalization: empty or invalid plan, falling back to goal={goal}")
        return _fallback_plan(query, route_hint, goal, upload_context=upload_context)

    normalized: List[Dict[str, str]] = []
    for idx, step in enumerate(plan, start=1):
        if not isinstance(step, dict):
            logger.warning(f"Plan normalization: step {idx} is not a dict (type={type(step).__name__}), skipping")
            continue

        tool = str(step.get("tool", "")).upper()
        if tool not in {"RAG", "WEB", "DOCTOR_REFERRAL"}:
            logger.warning(f"Plan normalization: step {idx} has invalid tool '{step.get('tool')}', defaulting to route_hint")
            tool = "WEB" if route_hint == "WEB" else "RAG"

        task = str(step.get("task", "")).strip()
        if not task:
            logger.warning(f"Plan normalization: step {idx} has empty task, generating default")
            task = f"Step {idx}: resolve part of query: {query}"

        normalized.append({"tool": tool, "task": task})

    if not normalized:
        logger.warning(f"Plan normalization: all steps discarded, falling back to goal={goal}")
        return _fallback_plan(query, route_hint, goal, upload_context=upload_context)

    # Fix #9: enforce max-step safety cap
    return normalized[:3]


# ---------------------------------------------------------------------------
# Public API — signature unchanged
# ---------------------------------------------------------------------------


def create_plan(
    query: str,
    memory: list,
    upload_context: Dict | None = None,
    last_tool_output: Dict | None = None,
) -> list:
    """
    Create a step-by-step plan:
    [
      {"tool":"RAG"|"WEB","task":"..."},
      ...
    ]

    Deterministic — no LLM calls. Max 3 steps.
    """
    # Fix #7: compute intelligence signals once, pass into helpers
    active_uploads = resolve_active_uploads(query, upload_context or {}, memory)
    logger.info(
        f"Planner resolver | uploaded_files_count={active_uploads.get('uploaded_files_count', 0)} "
        f"active_upload_ids={active_uploads.get('active_upload_ids', [])}"
    )

    # Merge resolved active_uploads into planner context so _has_upload()
    # and all downstream helpers see the full upload scope.
    planner_upload_context = {
        **(upload_context or {}),
        "active_uploads": active_uploads,
    }

    route_hint = route_query(query, memory, upload_context=upload_context, last_tool_output=last_tool_output)
    goal = detect_user_goal(query, memory, upload_context or {})
    logger.info(f"Planner goal alignment | goal={goal} route_hint={route_hint}")

    # Deterministic planning to avoid extra LLM calls under rate limits.
    plan = _fallback_plan(query, route_hint, goal, upload_context=planner_upload_context)

    # Fix #1: pass goal into normalize so fallback preserves original intent
    plan = _normalize_plan(plan, query, route_hint, goal, upload_context=planner_upload_context)

    logger.info(f"Deterministic planner generated {len(plan)} step(s)")
    return plan
