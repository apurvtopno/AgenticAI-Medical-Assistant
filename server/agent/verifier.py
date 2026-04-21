"""
Verifier — medical answer verification and deterministic safety enforcement.

Two-layer design:
  1. LLM layer   — factual consistency, clarity, redundancy cleanup, readability
  2. Safety layer — deterministic emergency warnings + disclaimers (no LLM reliance)

All safety-critical warnings are applied via deterministic post-processing
so they are never skipped by LLM instruction non-compliance.
"""

import os
import re
import json
from pathlib import Path
from dotenv import load_dotenv
from typing import Dict, List

from langchain_groq import ChatGroq
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser

from logger import logger


# Load environment variables
env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=env_path)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_EMERGENCY_KEYWORDS = [
    "chest pain",
    "difficulty breathing",
    "severe headache",
    "loss of consciousness",
    "stroke",
    "heart attack",
    "severe bleeding",
    "cannot breathe",
    "choking",
    "unconscious",
    "cardiac arrest",
    "anaphylaxis",
    "seizure",
    "severe allergic reaction",
    "suicidal",
    "overdose",
]

_EMERGENCY_WARNING = (
    "\n\n⚠️ IMPORTANT: These symptoms require immediate medical attention. "
    "Please consult a doctor or call emergency services."
)

_GENERAL_DISCLAIMER = (
    "\n\nNote: This is general information. Please consult a healthcare "
    "professional for personalized medical advice."
)

# Signals that indicate a failed/empty answer (Fix #7)
_FAILURE_SIGNALS = {"NO_WEB_RESULTS", "NO_DOCS_FOUND", "No useful information"}

# Regex to extract first JSON object from LLM output (Fix #6)
_JSON_BLOCK_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)


# ---------------------------------------------------------------------------
# Deprecated helpers (retained for compatibility)
# ---------------------------------------------------------------------------


# Deprecated: retained for compatibility, not used in primary safety path
def _fix_common_mistakes(text: str) -> str:
    """
    Post-processing to fix common spelling and grammar mistakes.
    
    Args:
        text: Text to clean
        
    Returns:
        Text with common mistakes fixed
    """
    # Common spelling mistakes to fix
    replacements = {
        "docctor": "doctor",
        "Docctor": "Doctor",
        "DOCCTOR": "DOCTOR",
        "medecine": "medicine",
        "Medecine": "Medicine",
        "paitent": "patient",
        "Paitent": "Patient",
        "symtpom": "symptom",
        "Symtpom": "Symptom",
        "treatement": "treatment",
        "Treatement": "Treatment",
        "heathcare": "healthcare",
        "Heathcare": "Healthcare",
        "diabetis": "diabetes",
        "Diabetis": "Diabetes",
        "proffessional": "professional",
        "Proffessional": "Professional",
        "emmergency": "emergency",
        "Emmergency": "Emergency",
        "imediately": "immediately",
        "Imediately": "Immediately",
    }
    
    # Apply replacements
    for mistake, correction in replacements.items():
        text = text.replace(mistake, correction)
    
    return text


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _format_memory(memory: List[Dict], limit: int = 5) -> str:
    """Format recent conversation turns for prompt context.

    Fix #8: supports both old and new memory key schemas:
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
        lines.append(f"Assistant: {r[:260]}")
    return "\n".join(lines)


def _get_llm(temperature: float = 0.2) -> ChatGroq:
    """Shared Groq client helper (Fix #4).

    Centralizes model config so verify_answer and reflect_answer
    share a single construction pattern.
    """
    return ChatGroq(
        groq_api_key=os.getenv("GROQ_API_KEY"),
        model_name="llama-3.3-70b-versatile",
        temperature=temperature,
    )


# ---------------------------------------------------------------------------
# Deterministic safety post-processor (Fix #2)
# ---------------------------------------------------------------------------


def _apply_medical_safety(answer: str, query: str = "") -> str:
    """Unified deterministic medical safety post-processor.

    Responsibilities:
    - detect emergency keywords from BOTH query + answer
    - append exactly one emergency warning (if applicable)
    - append exactly one general disclaimer (if missing)
    - prevent duplicates
    - preserve original answer content

    Used by verify_answer() and quick_safety_check().
    """
    if not answer:
        return answer

    answer_lower = answer.lower()
    query_lower = query.lower() if query else ""
    combined = answer_lower + " " + query_lower

    # --- Emergency detection from both query and answer ---
    emergency_source = []
    if any(kw in answer_lower for kw in _EMERGENCY_KEYWORDS):
        emergency_source.append("answer")
    if any(kw in query_lower for kw in _EMERGENCY_KEYWORDS):
        emergency_source.append("query")

    emergency_detected = bool(emergency_source)

    # Append exactly one emergency warning (prevent duplicates)
    if emergency_detected and _EMERGENCY_WARNING not in answer:
        answer = answer + _EMERGENCY_WARNING
        logger.info(
            f"Safety post-processor | emergency_detected=True "
            f"source={'+'.join(emergency_source)}"
        )

    # Append general disclaimer if not already present (prevent duplicates)
    disclaimer_present = (
        "consult" in answer.lower()
        or "healthcare professional" in answer.lower()
        or _GENERAL_DISCLAIMER in answer
    )
    if not disclaimer_present:
        answer = answer + _GENERAL_DISCLAIMER
        logger.info("Safety post-processor | disclaimer_added=True")

    return answer


# ---------------------------------------------------------------------------
# Reflection helpers (Fix #5, #6, #7)
# ---------------------------------------------------------------------------


def _safe_summarize_results(execution_results: list, max_items: int = 3, max_chars: int = 800) -> str:
    """Safely summarize execution results for reflection prompt (Fix #5).

    - keeps first max_items results
    - truncates each item to max_chars
    - ensures valid JSON structure is always preserved
    - never slices raw serialized JSON strings
    """
    if not execution_results:
        return "[]"

    summarized = []
    for item in execution_results[:max_items]:
        if isinstance(item, dict):
            # Truncate string values within the dict
            truncated = {}
            for k, v in item.items():
                sv = str(v)
                truncated[k] = sv[:max_chars] if len(sv) > max_chars else sv
            summarized.append(truncated)
        elif isinstance(item, str):
            summarized.append(item[:max_chars])
        else:
            summarized.append(str(item)[:max_chars])

    return json.dumps(summarized, ensure_ascii=True)


def _parse_reflection_json(raw: str) -> Dict:
    """Robust JSON extraction from LLM reflection output (Fix #6).

    - strips markdown fences
    - extracts first {...} block
    - falls back safely on parse failure
    - never crashes
    """
    text = raw.strip()

    # Strip markdown code fences
    if text.startswith("```"):
        lines = text.split("\n")
        # Remove first and last fence lines
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()

    # Try direct parse first
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except (json.JSONDecodeError, ValueError):
        pass

    # Extract first JSON object block
    match = _JSON_BLOCK_RE.search(text)
    if match:
        try:
            parsed = json.loads(match.group())
            if isinstance(parsed, dict):
                logger.info("Reflection | reflection_parse_fallback_used=True method=regex_extract")
                return parsed
        except (json.JSONDecodeError, ValueError):
            pass

    logger.warning(f"Reflection | reflection_parse_fallback_used=True method=total_failure raw_length={len(raw)}")
    return {}


def _reflection_failure_decision(answer: str) -> Dict:
    """Determine accept/retry on reflection failure (Fix #7).

    - retry if answer is empty
    - retry if answer contains known failure signals
    - otherwise accept (safer than unconditional accept)
    """
    if not answer or not answer.strip():
        logger.info("Reflection failure | decision=retry reason=empty_answer")
        return {"decision": "retry", "reason": "Answer is empty"}

    if any(sig in answer for sig in _FAILURE_SIGNALS):
        logger.info("Reflection failure | decision=retry reason=failure_signal_in_answer")
        return {"decision": "retry", "reason": "Answer contains failure signal"}

    logger.info("Reflection failure | decision=accept reason=reflection_unavailable")
    return {"decision": "accept", "reason": "Reflection unavailable"}


# ---------------------------------------------------------------------------
# Public API — signatures unchanged
# ---------------------------------------------------------------------------


def verify_answer(answer: str, query: str = "", memory: list | None = None) -> str:
    """
    Verifies and improves answer quality using query + memory context.

    Fix #1: LLM handles ONLY clarity/consistency/redundancy.
    Fix #2: deterministic safety post-processor handles all warnings.
    """
    memory = memory or []

    if not answer or answer.startswith("WEB_ERROR") or answer.startswith("TOOL_EXECUTION_ERROR"):
        return answer
    if answer in ["NO_WEB_RESULTS", "NO_DOCS_FOUND", "No useful information found"]:
        return answer

    try:
        logger.info("Verifying answer with LLM...")
        llm = _get_llm(temperature=0.2)
        prompt = ChatPromptTemplate.from_template(
            """
You are a medical answer verifier.

Conversation history:
{memory_text}

User query:
{query}

Draft answer:
{answer}

Tasks:
1) Ensure factual consistency and clarity.
2) Remove redundancy and keep concise readability.
3) Improve structure and flow where needed.

Do NOT add disclaimers or warnings — those are handled separately.

Return only the improved final answer.
"""
        )
        chain = prompt | llm | StrOutputParser()
        verified_answer = chain.invoke(
            {
                "answer": answer,
                "query": query,
                "memory_text": _format_memory(memory),
            }
        )
        verified_answer = verified_answer.strip()
    except Exception:
        logger.exception("Error during contextual verification")
        verified_answer = answer

    # Fix #2: deterministic safety post-processing (never skipped)
    verified_answer = _apply_medical_safety(verified_answer, query=query)

    return verified_answer


def reflect_answer(query: str, memory: list, answer: str, plan: list, execution_results: list) -> Dict:
    """
    Reflect on completeness and decide accept/retry (single retry enforced by caller).

    Fix #5: safe result summarization (no raw JSON truncation).
    Fix #6: robust JSON parsing from LLM output.
    Fix #7: smarter failure heuristics.
    """
    try:
        llm = _get_llm(temperature=0)
        prompt = ChatPromptTemplate.from_template(
            """
You are a reflection controller.
Decide if the answer fully addresses the user query using available evidence.

User query:
{query}

Conversation history:
{memory_text}

Plan used:
{plan}

Execution results summary:
{results}

Current answer:
{answer}

Return ONLY JSON:
{{"decision":"accept"|"retry","reason":"short reason"}}
"""
        )
        chain = prompt | llm | StrOutputParser()

        # Fix #5: safe summarization instead of raw JSON slicing
        results_text = _safe_summarize_results(execution_results)

        raw = chain.invoke(
            {
                "query": query,
                "memory_text": _format_memory(memory),
                "plan": json.dumps(plan, ensure_ascii=True),
                "results": results_text,
                "answer": answer,
            }
        ).strip()

        # Fix #6: robust JSON extraction
        parsed = _parse_reflection_json(raw)

        if not parsed:
            # Fix #7: smarter failure heuristic on empty parse
            return _reflection_failure_decision(answer)

        decision = str(parsed.get("decision", "accept")).lower()
        if decision not in {"accept", "retry"}:
            decision = "accept"

        logger.info(f"Reflection | decision={decision} reason={parsed.get('reason', '')}")
        return {"decision": decision, "reason": str(parsed.get("reason", "")).strip()}

    except Exception:
        logger.exception("Reflection failed")
        # Fix #7: smarter failure heuristic instead of unconditional accept
        return _reflection_failure_decision(answer)


def quick_safety_check(answer: str) -> str:
    """
    Quick safety check without LLM (fallback method).
    
    Adds warnings for serious symptoms detected by keyword matching.
    
    Args:
        answer: Generated answer
        
    Returns:
        Answer with safety warning if needed
    """
    # Fix #9: route through unified deterministic safety processor
    return _apply_medical_safety(answer, query="")
