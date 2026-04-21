"""
User-goal understanding for intent-first planning.

Production-safe deterministic intent classifier with heuristic scoring,
negation handling, and priority-ordered tie-breaking.
"""

import re
from typing import Dict, List

from logger import logger


# ---------------------------------------------------------------------------
# Goal labels — unchanged public contract
# ---------------------------------------------------------------------------

GOALS = {
    "DOCTOR_REFERRAL",
    "EXPLAIN",
    "COMPARE",
    "ADVISE",
    "ACTION_NEXT_STEP",
    "RISK_ASSESSMENT",
    "LIFESTYLE",
    "SPECIALIST_GUIDANCE",
    "FOLLOW_UP",
    "GENERAL_MEDICAL_KNOWLEDGE",
}

# 2) Deterministic priority ordering for tie-breaking.
# Higher-priority goals appear first — when scores tie, the first match wins.
GOAL_PRIORITY = [
    "DOCTOR_REFERRAL",
    "RISK_ASSESSMENT",
    "ACTION_NEXT_STEP",
    "SPECIALIST_GUIDANCE",
    "COMPARE",
    "LIFESTYLE",
    "ADVISE",
    "EXPLAIN",
    "FOLLOW_UP",
    "GENERAL_MEDICAL_KNOWLEDGE",
]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _tokenize(text: str) -> List[str]:
    """Extract word tokens using regex — punctuation-safe."""
    return re.findall(r"\b\w+\b", text.lower())


def _recent_text(memory: List[Dict], limit: int = 3) -> str:
    """
    Build lowercased text from recent conversation turns.

    Supports both old and new memory key schemas:
    - q / query  for the question
    - r / response / answer  for the response
    """
    if not memory:
        return ""
    parts = []
    for turn in memory[-limit:]:
        question = turn.get("q") or turn.get("query") or ""
        response = turn.get("r") or turn.get("response") or turn.get("answer") or ""
        parts.append(str(question))
        parts.append(str(response)[:300])
    return " ".join(parts).lower()


def _contains_unnegated_phrase(text: str, phrases: List[str]) -> bool:
    """
    Check whether any phrase appears in text WITHOUT being preceded by
    a simple negation word.

    Returns True only when at least one phrase is present and NOT negated.
    Returns False when every match is negated, or no match at all.
    """
    negation_patterns = [
        "not ", "no ", "isn't ", "isnt ", "aren't ", "arent ",
        "wasn't ", "wasnt ", "weren't ", "werent ",
        "don't ", "dont ", "doesn't ", "doesnt ",
        "hardly ", "never ", "rarely ", "barely ",
    ]
    found_any = False
    for phrase in phrases:
        if phrase not in text:
            continue
        found_any = True
        negated = False
        for neg in negation_patterns:
            # Check if negation word directly precedes the phrase
            neg_phrase = neg + phrase
            if neg_phrase in text:
                negated = True
                break
        if not negated:
            return True
    # If we found matches but all were negated, return False
    return False


def _select_winner(scores: Dict[str, int]) -> tuple:
    """
    Select winning goal with deterministic tie-breaking.

    Returns (goal, winning_score, confidence) where confidence is
    the gap between the best and second-best scores.
    """
    best_score = max(scores.values())
    # Collect all goals with the best score
    candidates = [g for g in GOAL_PRIORITY if scores.get(g, 0) == best_score]
    # Winner is the first in priority order
    winner = candidates[0] if candidates else "GENERAL_MEDICAL_KNOWLEDGE"

    # Calculate confidence: gap between best and second-best
    sorted_vals = sorted(scores.values(), reverse=True)
    second_best = sorted_vals[1] if len(sorted_vals) > 1 else 0
    confidence = best_score - second_best

    return winner, best_score, confidence


# ---------------------------------------------------------------------------
# Public API — signature unchanged
# ---------------------------------------------------------------------------


def detect_user_goal(query: str, memory: List[Dict], uploaded_context: Dict | None = None) -> str:
    """
    Detect the user's intent goal from query text, conversation memory,
    and upload context using deterministic heuristic scoring.

    Returns one of the GOALS labels.
    """
    q = (query or "").strip().lower()
    tokens = _tokenize(q)
    recent = _recent_text(memory)
    uploaded_context = uploaded_context or {}
    uploads = uploaded_context.get("uploaded_files", []) or []
    has_upload_context = bool(uploads or uploaded_context.get("last_uploaded_file"))

    scores: Dict[str, int] = {goal: 0 for goal in GOALS}

    # ------------------------------------------------------------------
    # Stage 1: Explicit risk / lifestyle / specialist signals
    # ------------------------------------------------------------------

    # DOCTOR_REFERRAL — explicit doctor discovery intent
    doctor_referral_phrases = [
        "doctor near me",
        "doctor nearby",
        "nearby doctor",
        "hospital near me",
        "nearby hospital",
        "specialist near me",
        "nearby specialist",
        "clinic near me",
        "nearby clinic",
        "physician near me",
        "nearest doctor",
        "closest doctor",
        "which doctor",
        "which specialist",
        "what doctor should i visit",
        "doctor for this",
        "doctor for this condition",
        "doctor for this issue",
        "who should i consult",
        "who should i see",
        "suggest doctor",
        "suggest me doctor",
        "recommend a doctor",
        "find a doctor",
        "find doctor",
        "see a doctor",
        "visit a doctor",
        "doctor for me",
    ]
    doctor_terms = ["doctor", "specialist", "hospital", "clinic", "physician"]
    referral_verbs = ["suggest", "recommend", "which", "what doctor", "should i visit", "should i see", "who should", "consult", "see a doctor", "visit a doctor", "find"]
    has_nearby_signal = any(p in q for p in ["near me", "nearby", "close by", "closest", "nearest"])
    has_doctor_terms = _contains_unnegated_phrase(q, doctor_terms)
    has_referral_action = any(p in q for p in referral_verbs)
    if any(p in q for p in doctor_referral_phrases) or has_doctor_terms:
        scores["DOCTOR_REFERRAL"] += 8
        if has_referral_action:
            scores["DOCTOR_REFERRAL"] += 2
        if has_nearby_signal:
            scores["DOCTOR_REFERRAL"] += 2

    # RISK_ASSESSMENT — with negation suppression (Fix #3)
    risk_phrases = ["is this dangerous", "dangerous", "serious", "urgent", "risk", "life threatening"]
    if _contains_unnegated_phrase(q, risk_phrases):
        scores["RISK_ASSESSMENT"] += 6

    # LIFESTYLE — behavioral/habit signals
    lifestyle_phrases = ["diet", "exercise", "lifestyle", "naturally", "natural", "food", "sleep",
                         "yoga", "meditation", "weight", "habit"]
    if any(p in q for p in lifestyle_phrases):
        scores["LIFESTYLE"] += 6
        scores["ADVISE"] += 1  # Reduced from +2 to avoid collision (Fix #7)

    # SPECIALIST_GUIDANCE
    specialist_phrases = ["specialist", "which doctor", "consult", "referral", "specialty"]
    if any(p in q for p in specialist_phrases):
        scores["SPECIALIST_GUIDANCE"] += 6

    # ------------------------------------------------------------------
    # Stage 2: Upload + report semantics
    # ------------------------------------------------------------------

    if has_upload_context and any(x in q for x in ["report", "value", "result", "file"]):
        scores["EXPLAIN"] += 2
        scores["FOLLOW_UP"] += 1

    if has_upload_context and len(uploads) >= 2 and any(x in q for x in ["both", "common", "compare"]):
        scores["COMPARE"] += 3

    # ------------------------------------------------------------------
    # Stage 3: Structural / verb-based intent signals
    # ------------------------------------------------------------------

    # ACTION_NEXT_STEP — treatment/decision verbs (Fix #7: stronger)
    if q.startswith(("should ", "can ", "do ", "is ", "am i ", "need ")):
        scores["ACTION_NEXT_STEP"] += 2
        scores["ADVISE"] += 1
    if "what should i do" in q or "next step" in q or "what now" in q:
        scores["ACTION_NEXT_STEP"] += 5
    action_verbs = ["start taking", "stop taking", "switch to", "get tested", "go to hospital",
                    "take this", "avoid this", "proceed"]
    if any(v in q for v in action_verbs):
        scores["ACTION_NEXT_STEP"] += 3

    # COMPARE
    compare_phrases = ["compare", "difference", "similar", "versus", "vs"]
    if any(p in q for p in compare_phrases):
        scores["COMPARE"] += 6
    # "common" and "both" only score compare when they appear alongside compare-intent context
    if any(p in q for p in ["common", "both"]) and any(p in q for p in ["between", "and", "or", "compare"]):
        scores["COMPARE"] += 3

    # EXPLAIN
    explain_phrases = ["explain", "mean", "understand", "interpret", "elaborate", "summarize"]
    if any(p in q for p in explain_phrases):
        scores["EXPLAIN"] += 5

    # ADVISE — recommendation verbs (moderate, Fix #7)
    advise_phrases = ["can this", "would this", "should i", "help", "improve", "treatment option",
                      "recommend", "suggestion", "advice"]
    if any(p in q for p in advise_phrases):
        scores["ADVISE"] += 4

    # LIFESTYLE fine-tuning: "change my diet", "should I exercise" → LIFESTYLE stronger (Fix #7)
    lifestyle_action = ["change my diet", "change diet", "start exercising", "stop eating",
                        "eat more", "eat less", "lose weight", "gain weight"]
    if any(p in q for p in lifestyle_action):
        scores["LIFESTYLE"] += 3
        # Reduce ACTION_NEXT_STEP to let LIFESTYLE win for behavioral queries
        if scores["ACTION_NEXT_STEP"] > 0:
            scores["ACTION_NEXT_STEP"] = max(0, scores["ACTION_NEXT_STEP"] - 1)

    # ------------------------------------------------------------------
    # Stage 4: Conversation continuity / follow-up (Fix #4, #5)
    # ------------------------------------------------------------------

    # Pronoun-based follow-up detection — punctuation-safe (Fix #4)
    context_pronouns = {"this", "that", "it", "these", "both"}
    has_pronoun = bool(context_pronouns & set(tokens))

    if has_pronoun:
        scores["FOLLOW_UP"] += 3
        if has_upload_context:
            scores["EXPLAIN"] += 1

    # (Fix #5) Removed: question-mark-only FOLLOW_UP scoring.
    # FOLLOW_UP now depends on pronouns, upload context, and memory-dependent short phrasing.

    # Memory-dependent short follow-up (omitted noun phrases)
    if recent and any(x in recent for x in ["report", "uploaded", "lab", "result"]):
        if len(tokens) <= 8 and has_pronoun:
            scores["FOLLOW_UP"] += 3

    # Very short queries with memory context suggest follow-up
    if recent and len(tokens) <= 4 and not has_upload_context:
        if has_pronoun or any(x in q for x in ["more", "also", "else", "again"]):
            scores["FOLLOW_UP"] += 2

    # ------------------------------------------------------------------
    # Stage 5: General medical knowledge (no upload context)
    # ------------------------------------------------------------------

    if not has_upload_context and any(
        x in q for x in ["what is", "causes", "symptoms", "treatment", "disease", "condition"]
    ):
        scores["GENERAL_MEDICAL_KNOWLEDGE"] += 6

    # ------------------------------------------------------------------
    # Stage 6: Fallback scoring — FINAL stage only (Fix #6)
    # ------------------------------------------------------------------

    # Upload fallback: if upload exists but no explicit goal scored
    if has_upload_context and max(scores.values()) == 0:
        scores["FOLLOW_UP"] += 2
        scores["EXPLAIN"] += 2

    # Default fallback: if still no scores at all
    if max(scores.values()) == 0:
        scores["GENERAL_MEDICAL_KNOWLEDGE"] = 1

    # ------------------------------------------------------------------
    # Winner selection with deterministic tie-breaking (Fix #2)
    # and confidence logging (Fix #8)
    # ------------------------------------------------------------------

    goal, winning_score, confidence = _select_winner(scores)

    logger.info(
        f"User goal detected | goal={goal} score={winning_score} "
        f"confidence={confidence} scores={scores}"
    )

    return goal
