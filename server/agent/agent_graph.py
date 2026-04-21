"""
Agent Graph - planning-based LangGraph workflow.

Production-safe orchestration with typed state, immutable updates,
and deterministic retry semantics.
"""

import re
from typing import Dict, List
from typing_extensions import TypedDict

from langgraph.graph import END, StateGraph

from logger import logger
from tools.rag_tool import rag_tool
from tools.web_tool import web_search_tool_simple as web_search_tool
from agent.memory import (
    get_memory,
    save_memory,
    get_last_upload_context,
    get_all_upload_contexts,
    get_last_tool_trace,
    get_session_state,
    save_tool_trace,
)
from agent.planner import create_plan
from agent.verifier import verify_answer, reflect_answer
from agent.upload_resolver import resolve_active_uploads
from agent.intent import detect_user_goal
from agent.doctor_referral_agent import run_doctor_referral_agent


# ---------------------------------------------------------------------------
# 8) STRONGLY TYPED GRAPH STATE
# ---------------------------------------------------------------------------


class AgentState(TypedDict, total=False):
    query: str
    memory: list
    session_id: str
    retry_count: int
    upload_context: dict
    active_uploads: dict
    plan: list
    execution_results: list
    aggregated_result: str
    verified_answer: str
    final_answer: str
    tools_used: list
    skip_reflection: bool
    should_retry: bool
    retry_plan: list
    # Auxiliary fields carried through the graph
    last_tool_output: dict
    user_goal: str
    steps_trace: list
    reflection: dict
    session_gps: tuple
    user_location: str
    report_address: str
    uploaded_documents: list
    ocr_failed_files: list
    uploaded_documents: list
    ocr_failed_files: list


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _is_invalid_result(result: str) -> bool:
    if result is None:
        return True
    text = str(result).strip()
    if not text:
        return True
    if text in {"NO_WEB_RESULTS", "NO_DOCS_FOUND"}:
        return True
    if text.startswith("WEB_ERROR") or text.startswith("TOOL_EXECUTION_ERROR"):
        return True
    return False


def _dedupe_blocks(blocks: List[str]) -> List[str]:
    seen = set()
    deduped = []
    for block in blocks:
        normalized = " ".join(block.lower().split())
        if normalized and normalized not in seen:
            seen.add(normalized)
            deduped.append(block.strip())
    return deduped


def sanitize_user_response(answer: str) -> str:
    text = str(answer or "").strip()
    if not text:
        return "I could not generate a clear medical explanation from the available context."

    text = re.sub(r"(?im)^\s*\[step\s*\d+[^\]]*\]\s*", "", text)
    text = re.sub(r"(?im)^\s*(question|retrieved report evidence|planner step text)\s*:?\s*$", "", text)
    text = re.sub(r"(?im)^\s*(planning complete|execution complete|aggregation complete|verification complete|reflection.*)$", "", text)
    text = re.sub(r"(?im)^\s*⚠️\s*model rate limit reached.*$", "", text)
    text = re.sub(r"(?im)^\s*retrieved (medical )?evidence\s*:?\s*$", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def _is_report_explanation_query(query: str, upload_context: Dict) -> bool:
    q = (query or "").lower()
    report_markers = [
        "this report",
        "explain this report",
        "explain the report",
        "what does this mean",
        "elaborate",
        "summarize this",
        "values",
        "abnormal",
        "report",
    ]
    has_upload = bool(upload_context.get("last_uploaded_file") or upload_context.get("uploaded_files"))
    return has_upload and any(m in q for m in report_markers)


# ---------------------------------------------------------------------------
# 3) FIXED VERIFICATION LOGIC — medical safety first
# ---------------------------------------------------------------------------


def _should_verify(state: AgentState) -> bool:
    """
    Decide whether verification is required.

    Returns True for nearly all valid medical answers to ensure safety.
    Only skips when there is genuinely nothing to verify.
    """
    tools_used = state.get("tools_used", [])
    aggregated_result = str(state.get("aggregated_result", "") or "")
    query = state.get("query", "")
    upload_context = state.get("upload_context", {}) or {}

    # Nothing to verify — skip
    if not aggregated_result.strip():
        return False

    # Any tool was used → verify
    if tools_used:
        return True

    # Fallback text present → verify
    if "No useful information found" in aggregated_result or "NO_DOCS_FOUND" in aggregated_result:
        return True

    # Contradictory connectors → verify
    lower = aggregated_result.lower()
    if "however" in lower and "but" in lower:
        return True

    # Report explanation queries → verify (medical safety)
    if _is_report_explanation_query(query, upload_context):
        return True

    # Non-empty result → verify (safety default)
    if aggregated_result.strip():
        return True

    return False


# ---------------------------------------------------------------------------
# Backward-compatible combination helper
# ---------------------------------------------------------------------------


def combine_results(rag_result: str, web_result: str) -> str:
    """
    Backward-compatible combination helper.
    """
    blocks = []
    if rag_result and str(rag_result).strip():
        blocks.append(str(rag_result).strip())
    if web_result and str(web_result).strip():
        blocks.append(str(web_result).strip())
    deduped = _dedupe_blocks(blocks)
    if not deduped:
        return ""
    return "\n\n".join(deduped)


# ---------------------------------------------------------------------------
# 9) LEGACY COMPATIBILITY HELPERS — not used in main graph path
# ---------------------------------------------------------------------------


def process_results(state: Dict) -> Dict:
    """
    Backward-compatible processing helper.
    """
    # LEGACY COMPATIBILITY HELPERS — not used in main graph path
    result = state.get("result", "")
    if isinstance(result, dict):
        state["final_result"] = combine_results(result.get("rag", ""), result.get("web", ""))
    else:
        state["final_result"] = str(result)
    return state


def run_tool(state: Dict) -> Dict:
    """
    Backward-compatible single-step tool execution helper.
    """
    # LEGACY COMPATIBILITY HELPERS — not used in main graph path
    query = state.get("query", "")
    tool = str(state.get("tool", "RAG")).upper()
    session_id = state.get("session_id", "")
    upload_context = state.get("upload_context", {})
    active_upload = state.get("active_uploads", {})
    active_upload_ids = active_upload.get("active_upload_ids", [])
    active_files = active_upload.get("active_files", [])
    upload_id = active_upload_ids[0] if len(active_upload_ids) == 1 else ""
    latest_file = active_files[0] if len(active_files) == 1 else ""
    logger.info(
        f"run_tool context | uploaded_files_count={active_upload.get('uploaded_files_count', 0)} "
        f"active_upload_ids={active_upload_ids} source={active_upload.get('source', '')}"
    )

    uploaded_docs = state.get("uploaded_documents", []) or []
    ocr_failed = state.get("ocr_failed_files", []) or []
    logger.info(f"Documents in memory: {len(uploaded_docs)}")
    has_upload_context = bool(active_upload.get("uploaded_files_count", 0) or active_upload_ids or active_files)
    if has_upload_context and not uploaded_docs:
        logger.warning("Documents in memory: 0 (ingestion may have failed)")

    if tool == "BOTH":
        if has_upload_context and not uploaded_docs and ocr_failed:
            rag_result = (
                "Document was uploaded but text could not be extracted clearly. "
                "Please upload a clearer image."
            )
        else:
            rag_result = rag_tool(
                query,
                session_id=session_id,
                upload_id=upload_id,
                latest_file=latest_file,
                upload_ids=active_upload_ids if len(active_upload_ids) > 1 else None,
            )
        web_result = web_search_tool(query)
        state["result"] = {"rag": rag_result, "web": web_result}
        state["tool_used"] = "BOTH"
        return state

    if tool == "WEB":
        web_result = web_search_tool(query)
        if _is_invalid_result(web_result):
            state["result"] = "No useful web results found"
            state["tool_used"] = "WEB (failed)"
            return state
        state["result"] = web_result
        state["tool_used"] = "WEB"
        return state

    if has_upload_context and not uploaded_docs and ocr_failed:
        rag_result = (
            "Document was uploaded but text could not be extracted clearly. "
            "Please upload a clearer image."
        )
    else:
        rag_result = rag_tool(
            query,
            session_id=session_id,
            upload_id=upload_id,
            latest_file=latest_file,
            upload_ids=active_upload_ids if len(active_upload_ids) > 1 else None,
        )
    if _is_invalid_result(rag_result):
        fallback = web_search_tool(query)
        if _is_invalid_result(fallback):
            state["result"] = "No useful information found in documents or web"
            state["tool_used"] = "BOTH (failed)"
            return state
        state["result"] = fallback
        state["tool_used"] = "WEB (fallback)"
        return state

    state["result"] = rag_result
    state["tool_used"] = "RAG"
    return state


def decide_tool(state: Dict) -> Dict:
    """
    Backward-compatible shim using the new LLM router.
    """
    # LEGACY COMPATIBILITY HELPERS — not used in main graph path
    from agent.router import route_query

    query = state.get("query", "")
    memory = state.get("memory", [])
    state["tool"] = route_query(
        query,
        memory,
        upload_context=state.get("upload_context", {}),
        last_tool_output=state.get("last_tool_output", {}),
    )
    return state


# ---------------------------------------------------------------------------
# Graph nodes — all use AgentState and structured logging (5)
# ---------------------------------------------------------------------------


def plan_node(state: AgentState) -> AgentState:
    logger.info("Planning started")
    query = state.get("query", "")
    memory = state.get("memory", [])
    upload_context = state.get("upload_context", {})
    last_tool_output = state.get("last_tool_output", {})
    active_uploads = resolve_active_uploads(query, upload_context, memory)
    user_goal = detect_user_goal(query, memory, upload_context)
    logger.info(
        f"Planner upload resolution | active_upload_ids={active_uploads.get('active_upload_ids', [])} "
        f"source={active_uploads.get('source', '')} goal={user_goal}"
    )
    plan = create_plan(
        query,
        memory,
        upload_context=upload_context,
        last_tool_output=last_tool_output,
    )
    if user_goal == "EXPLAIN" and _is_report_explanation_query(query, upload_context) and len(plan) > 1:
        # Collapse report explanation to one RAG generation.
        plan = [plan[0]]

    state["active_uploads"] = active_uploads
    state["user_goal"] = user_goal
    state["plan"] = plan
    state["steps_trace"] = ["Planning complete"]
    logger.info(f"Plan generated: {plan}")
    return state


# ---------------------------------------------------------------------------
# 2) FIXED ACTIVE UPLOAD PROPAGATION — explicit parameter passing
# ---------------------------------------------------------------------------


def execute_plan(
    plan: list,
    session_id: str = "",
    active_uploads: dict | None = None,
    state: AgentState | None = None,
) -> list:
    """
    Execute each step in the plan with RAG or WEB tools.
    Returns list of per-step execution records.

    Receives `active_uploads` directly instead of reading nested
    mutable upload_context — guarantees retry-safe upload resolution.
    """
    outputs = []
    active_uploads = active_uploads or {}

    # Safely resolve upload identifiers from explicit parameter
    upload_ids = active_uploads.get("active_upload_ids", [])
    active_files = active_uploads.get("active_files", [])
    upload_id = upload_ids[0] if len(upload_ids) == 1 else ""
    latest_file = active_files[0] if len(active_files) == 1 else ""

    logger.info(
        f"execute_plan resolution | uploaded_files_count={active_uploads.get('uploaded_files_count', 0)} "
        f"active_upload_ids={upload_ids} source={active_uploads.get('source', '')}"
    )

    for idx, step in enumerate(plan, start=1):
        tool = str(step.get("tool", "RAG")).upper()
        task = str(step.get("task", "")).strip()
        query_for_step = task or "Execute retrieval step"

        try:
            if tool == "DOCTOR_REFERRAL":
                referral_state = {
                    "query": (state.get("query", "") if state else query_for_step),
                    "memory": (state.get("memory", []) if state else []),
                    "session_id": session_id,
                    "upload_context": (state.get("upload_context", {}) if state else {}),
                    "session_gps": (state.get("session_gps") if state else None),
                    "user_location": (state.get("user_location", "") if state else ""),
                    "report_address": (state.get("report_address", "") if state else ""),
                }
                referral_result = run_doctor_referral_agent(referral_state)
                result = referral_result.get("result", "")
                tool = "DOCTOR_REFERRAL"
            elif tool == "WEB":
                result = web_search_tool(query_for_step)
            else:
                uploaded_docs = (state.get("uploaded_documents", []) if state else []) or []
                ocr_failed = (state.get("ocr_failed_files", []) if state else []) or []
                logger.info(f"Documents in memory: {len(uploaded_docs)}")
                has_upload_context = bool(active_uploads.get("uploaded_files_count", 0) or upload_ids or active_files)
                if has_upload_context and not uploaded_docs:
                    logger.warning("Documents in memory: 0 (ingestion may have failed)")
                if has_upload_context and not uploaded_docs and ocr_failed:
                    result = (
                        "Document was uploaded but text could not be extracted clearly. "
                        "Please upload a clearer image."
                    )
                else:
                    result = rag_tool(
                        query_for_step,
                        session_id=session_id,
                        upload_id=upload_id,
                        latest_file=latest_file,
                        upload_ids=upload_ids if len(upload_ids) > 1 else None,
                    )
                tool = "RAG"
        except Exception as exc:
            result = f"TOOL_EXECUTION_ERROR: {exc}"

        outputs.append(
            {
                "step": idx,
                "tool": tool,
                "task": task,
                "result": result,
                "ok": not _is_invalid_result(result),
            }
        )
    return outputs


# ---------------------------------------------------------------------------
# 1) FIXED MUTABLE STATE SIDE EFFECTS — immutable dict copy updates
# ---------------------------------------------------------------------------


def execute_node(state: AgentState) -> AgentState:
    logger.info("Executing tools")
    plan = state.get("plan", [])

    # On retry, use retry_plan (delta only) instead of the full accumulated plan
    retry_plan = state.get("retry_plan", [])
    if retry_plan:
        plan = retry_plan

    session_id = state.get("session_id", "")

    # IMMUTABLE: create a fresh upload_context copy instead of mutating in-place
    upload_context = {
        **state.get("upload_context", {}),
        "active_query": state.get("query", ""),
        "active_uploads": state.get("active_uploads", {}),
    }

    # Pass active_uploads directly — no nested mutable reading
    active_uploads = state.get("active_uploads", {})

    execution_results = execute_plan(
        plan,
        session_id=session_id,
        active_uploads=active_uploads,
        state=state,
    )

    state["upload_context"] = upload_context
    state["execution_results"] = execution_results
    state["retry_plan"] = []  # Clear after use
    state.setdefault("steps_trace", []).append("Execution complete")
    logger.info(f"Executed {len(execution_results)} plan step(s)")
    return state


def aggregate_node(state: AgentState) -> AgentState:
    logger.info("Aggregating results")
    execution_results = state.get("execution_results", [])
    readable_blocks = []
    tools_used = []

    for record in execution_results:
        result = str(record.get("result", "")).strip()
        if _is_invalid_result(result):
            continue
        tool = record.get("tool", "RAG")
        tools_used.append(tool)
        readable_blocks.append(result)

    deduped = _dedupe_blocks(readable_blocks)
    aggregated = "\n\n".join(deduped).strip()
    if not aggregated:
        aggregated = "No useful information found in documents or web."

    state["aggregated_result"] = aggregated
    state["tools_used"] = sorted(list(set(tools_used)))
    state.setdefault("steps_trace", []).append("Aggregation complete")
    logger.info("Aggregation complete")

    session_id = state.get("session_id", "")
    query = state.get("query", "")
    if session_id:
        save_tool_trace(
            session_id=session_id,
            query=query,
            tools_used=state.get("tools_used", []),
            aggregated_result=aggregated,
        )
    return state


def verify_node(state: AgentState) -> AgentState:
    logger.info("Verification started")
    if state.get("user_goal") == "DOCTOR_REFERRAL":
        state["verified_answer"] = state.get("aggregated_result", "")
        state.setdefault("steps_trace", []).append("Verification skipped (doctor referral)")
        state["skip_reflection"] = True
        logger.info("Verification skipped for doctor referral")
        return state
    if not _should_verify(state):
        state["verified_answer"] = state.get("aggregated_result", "")
        state.setdefault("steps_trace", []).append("Verification skipped")
        state["skip_reflection"] = True
        logger.info("Verification skipped (empty aggregated result)")
        return state

    query = state.get("query", "")
    memory = state.get("memory", [])
    aggregated_result = state.get("aggregated_result", "")
    verified_answer = verify_answer(aggregated_result, query=query, memory=memory)
    state["verified_answer"] = verified_answer
    state.setdefault("steps_trace", []).append("Verification complete")
    state["skip_reflection"] = False
    logger.info("Verification complete")
    return state


# ---------------------------------------------------------------------------
# 4) FIXED REFLECTION RETRY — isolated retry_plan, no plan accumulation
# ---------------------------------------------------------------------------


def reflect_node(state: AgentState) -> AgentState:
    logger.info("Reflection started")
    if bool(state.get("skip_reflection", True)):
        state["reflection"] = {"decision": "accept", "reason": "Reflection disabled by default"}
        state["should_retry"] = False
        state.setdefault("steps_trace", []).append("Reflection skipped")
        return state

    query = state.get("query", "")
    memory = state.get("memory", [])
    plan = state.get("plan", [])
    execution_results = state.get("execution_results", [])
    verified_answer = state.get("verified_answer", "")

    reflection = reflect_answer(
        query=query,
        memory=memory,
        answer=verified_answer,
        plan=plan,
        execution_results=execution_results,
    )
    state["reflection"] = reflection
    state.setdefault("steps_trace", []).append(f"Reflection: {reflection.get('decision', 'accept')}")

    retries = int(state.get("retry_count", 0))
    decision = reflection.get("decision", "accept")

    should_retry = decision == "retry" and retries < 1
    state["should_retry"] = should_retry

    if should_retry:
        state["retry_count"] = retries + 1
        retry_note = reflection.get("reason", "Answer incomplete, retrying once with improved context.")
        # FIXED: Use isolated retry_plan instead of appending to the original plan.
        # Only the delta step is executed on retry — old steps are NOT duplicated.
        state["retry_plan"] = [{"tool": "WEB", "task": f"Retry context: {query}. Focus: {retry_note}"}]
        logger.info("Reflection requested one retry; retry_plan set (original plan preserved)")
    else:
        state["retry_count"] = retries
        state["retry_plan"] = []

    return state


def _reflection_route(state: AgentState) -> str:
    if bool(state.get("skip_reflection", True)):
        return "end"
    if bool(state.get("should_retry", False)):
        state["should_retry"] = False
        return "retry"
    return "end"


# ---------------------------------------------------------------------------
# 7) SINGLE SANITIZATION — only in finalize_node
# ---------------------------------------------------------------------------


def finalize_node(state: AgentState) -> AgentState:
    raw = state.get("verified_answer", "No answer generated")
    state["final_answer"] = sanitize_user_response(raw)
    return state


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------


def create_agent_graph():
    """
    Workflow:
    plan -> execute -> aggregate -> verify -> reflect
                     ^___________________retry________|
    """
    workflow = StateGraph(AgentState)

    workflow.add_node("plan", plan_node)
    workflow.add_node("execute", execute_node)
    workflow.add_node("aggregate", aggregate_node)
    workflow.add_node("verify", verify_node)
    workflow.add_node("reflect", reflect_node)
    workflow.add_node("finalize", finalize_node)

    workflow.set_entry_point("plan")
    workflow.add_edge("plan", "execute")
    workflow.add_edge("execute", "aggregate")
    workflow.add_edge("aggregate", "verify")
    workflow.add_edge("verify", "reflect")
    workflow.add_conditional_edges(
        "reflect",
        _reflection_route,
        {
            "retry": "execute",
            "end": "finalize",
        },
    )
    workflow.add_edge("finalize", END)
    return workflow.compile()


agent_graph = create_agent_graph()


# ---------------------------------------------------------------------------
# Public API — signatures unchanged
# ---------------------------------------------------------------------------


def run_agent(query: str, session_id: str) -> str:
    """
    Main entry point. Keeps API contract unchanged.
    Returns: sanitized answer string.
    """
    logger.info(f"Agent started for session: {session_id}")
    try:
        memory = get_memory(session_id)
        upload_context = get_last_upload_context(session_id)
        uploaded_files = get_all_upload_contexts(session_id)
        upload_context["uploaded_files"] = uploaded_files
        last_tool_output = get_last_tool_trace(session_id)
        session_state = get_session_state(session_id, keys=["uploaded_documents", "ocr_failed_files"])
        uploaded_documents = session_state.get("uploaded_documents", [])
        ocr_failed_files = session_state.get("ocr_failed_files", [])
        logger.info(
            f"Agent context | session_id={session_id} upload_id={upload_context.get('upload_id', '')} "
            f"latest_file={upload_context.get('last_uploaded_file', '')} uploaded_files_count={len(uploaded_files)}"
        )
        initial_state: AgentState = {
            "query": query,
            "memory": memory,
            "session_id": session_id,
            "retry_count": 0,
            "upload_context": upload_context,
            "last_tool_output": last_tool_output,
            "report_address": str(upload_context.get("report_address", "") or ""),
            "uploaded_documents": uploaded_documents if isinstance(uploaded_documents, list) else [],
            "ocr_failed_files": ocr_failed_files if isinstance(ocr_failed_files, list) else [],
        }
        result = agent_graph.invoke(initial_state)
        # 7) No double sanitization — finalize_node already sanitized
        final_answer = result.get("final_answer", "No answer generated")
        save_memory(session_id, query, final_answer)
        return final_answer
    except Exception as exc:
        logger.exception("Agent execution failed")
        return f"Error: Agent execution error: {exc}"


# ---------------------------------------------------------------------------
# 6) SAFE ERROR BOUNDARY on run_agent_detailed
# ---------------------------------------------------------------------------


def run_agent_detailed(query: str, session_id: str, request_upload_context: Dict | None = None) -> Dict:
    """
    Detailed execution output for UI progress/trace while preserving existing API shape.
    Returns: {"answer": str}
    """
    try:
        logger.info(f"Agent started (detailed) for session: {session_id}")
        memory = get_memory(session_id)
        upload_context = get_last_upload_context(session_id)
        uploaded_files = get_all_upload_contexts(session_id)
        upload_context["uploaded_files"] = uploaded_files

        request_upload_context = request_upload_context or {}
        req_latest_upload_id = str(request_upload_context.get("latest_upload_id", "") or "").strip()
        req_latest_file_name = str(request_upload_context.get("latest_file_name", "") or "").strip()
        req_uploaded_files = request_upload_context.get("uploaded_files", []) or []
        req_user_location = str(request_upload_context.get("user_location", "") or "").strip()
        req_user_lat = request_upload_context.get("user_lat")
        req_user_lon = request_upload_context.get("user_lon")
        if req_latest_upload_id:
            upload_context["upload_id"] = req_latest_upload_id
        if req_latest_file_name:
            upload_context["last_uploaded_file"] = req_latest_file_name
        if isinstance(req_uploaded_files, list) and req_uploaded_files:
            merged = []
            seen = set()
            for item in list(upload_context.get("uploaded_files", [])) + list(req_uploaded_files):
                if not isinstance(item, dict):
                    continue
                key = (str(item.get("upload_id", "")), str(item.get("file_name", "")))
                if key in seen:
                    continue
                seen.add(key)
                merged.append(item)
            upload_context["uploaded_files"] = merged
        if req_user_location:
            upload_context["user_location"] = req_user_location

        last_tool_output = get_last_tool_trace(session_id)
        session_state = get_session_state(session_id, keys=["uploaded_documents", "ocr_failed_files"])
        uploaded_documents = session_state.get("uploaded_documents", [])
        ocr_failed_files = session_state.get("ocr_failed_files", [])
        logger.info(
            f"Agent context detailed | session_id={session_id} upload_id={upload_context.get('upload_id', '')} "
            f"latest_file={upload_context.get('last_uploaded_file', '')} "
            f"uploaded_files_count={len(upload_context.get('uploaded_files', []))}"
        )
        initial_state: AgentState = {
            "query": query,
            "memory": memory,
            "session_id": session_id,
            "retry_count": 0,
            "upload_context": upload_context,
            "last_tool_output": last_tool_output,
            "user_location": req_user_location,
            "report_address": str(upload_context.get("report_address", "") or ""),
            "uploaded_documents": uploaded_documents if isinstance(uploaded_documents, list) else [],
            "ocr_failed_files": ocr_failed_files if isinstance(ocr_failed_files, list) else [],
        }
        if req_user_lat is not None and req_user_lon is not None:
            try:
                initial_state["session_gps"] = (float(req_user_lat), float(req_user_lon))
            except (TypeError, ValueError):
                logger.warning("Invalid GPS coordinates in request context")
        logger.info(
            f"LangGraph initial state | session_id={session_id} "
            f"upload_id={upload_context.get('upload_id', '')} "
            f"uploaded_files_count={len(upload_context.get('uploaded_files', []))}"
        )
        result = agent_graph.invoke(initial_state)
        # 7) No double sanitization — finalize_node already sanitized
        final_answer = result.get("final_answer", "No answer generated")
        save_memory(session_id, query, final_answer)
        return {
            "answer": final_answer,
        }
    except Exception:
        # 6) Never expose raw exception strings to UI
        logger.exception("Agent detailed execution failed")
        return {
            "answer": "The assistant encountered an internal issue. Please try again.",
        }
