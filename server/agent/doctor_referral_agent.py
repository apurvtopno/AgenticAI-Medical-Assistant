"""
Doctor Referral Agent
Specialized sub-agent for doctor discovery and visit preparation.
"""

import os
import re
from functools import lru_cache
from typing import Dict, List, Tuple

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_groq import ChatGroq

from logger import logger
from agent.memory import get_session_state, save_session_state
from tools.local_provider_search_tool import find_nearby_providers

_DEFAULT_CITY_ENV = os.getenv("DEFAULT_CITY")
if _DEFAULT_CITY_ENV:
    logger.warning("DEFAULT_CITY is set (%s). Remove in production.", _DEFAULT_CITY_ENV)


_SPECIALTY_CHOICES = [
    "General Physician",
    "Internal Medicine",
    "Hematologist",
    "Nephrologist",
    "Gastroenterologist",
    "Cardiologist",
    "Dermatologist",
    "Pediatrician",
    "Endocrinologist",
    "Gynecologist",
    "Orthopedician",
    "Psychiatrist",
    "Emergency Medicine",
]

_SPECIALTY_BY_ISSUE = {
    "iron deficiency anemia": ["Hematologist", "General Physician"],
    "anemia": ["Hematologist", "General Physician"],
    "infection concern": ["General Physician", "Internal Medicine"],
    "kidney concern": ["Nephrologist"],
    "liver concern": ["Gastroenterologist"],
    "heart concern": ["Cardiologist"],
    "skin concern": ["Dermatologist"],
    "child health concern": ["Pediatrician"],
    "diabetes or glucose issue": ["Endocrinologist"],
    "female hormonal concern": ["Gynecologist"],
    "bone/joint concern": ["Orthopedician"],
    "mental health concern": ["Psychiatrist"],
}

_ISSUE_RULES: List[Tuple[str, List[str]]] = [
    ("iron deficiency anemia", ["low hb", "low hemoglobin", "low hgb", "microcytic", "iron deficiency", "anemia"]),
    ("infection concern", ["high wbc", "fever", "chills", "infection", "elevated crp", "raised esr"]),
    ("kidney concern", ["creatinine", "egfr", "bun", "renal", "kidney", "proteinuria", "albuminuria"]),
    ("liver concern", ["alt", "ast", "bilirubin", "sgpt", "sgot", "alkaline phosphatase", "liver"]),
    ("heart concern", ["chest pain", "palpitations", "troponin", "ecg", "ekg", "bp high", "hypertension", "heart"]),
    ("skin concern", ["rash", "itch", "eczema", "psoriasis", "acne", "skin"]),
    ("child health concern", ["child", "pediatric", "infant", "toddler", "baby"]),
    ("diabetes or glucose issue", ["glucose", "hba1c", "diabetes", "sugar"]),
    ("female hormonal concern", ["pcos", "irregular period", "amenorrhea", "menstrual", "ovary", "pelvic", "gynec"]),
    ("bone/joint concern", ["bone", "joint", "fracture", "arthritis", "back pain", "orthopedic"]),
    ("mental health concern", ["anxiety", "depression", "panic", "suicidal", "mental health", "insomnia"]),
]

_SYMPTOM_KEYWORDS = [
    "fever",
    "headache",
    "dizziness",
    "fatigue",
    "weakness",
    "nausea",
    "vomiting",
    "chest pain",
    "shortness of breath",
    "cough",
    "rash",
    "itching",
    "abdominal pain",
    "diarrhea",
    "constipation",
    "weight loss",
    "weight gain",
    "palpitations",
    "swelling",
    "joint pain",
    "bleeding",
    "blood in urine",
    "burning urination",
    "urinary frequency",
    "irregular periods",
    "anxiety",
    "depression",
    "insomnia",
]

_EMERGENCY_KEYWORDS = [
    "severe chest pain",
    "difficulty breathing",
    "shortness of breath at rest",
    "fainting",
    "loss of consciousness",
    "stroke",
    "seizure",
    "uncontrolled bleeding",
    "suicidal",
    "severe allergic reaction",
    "anaphylaxis",
]

_URGENT_KEYWORDS = [
    "high fever",
    "worsening pain",
    "severe pain",
    "confusion",
    "persistent vomiting",
    "black stool",
    "blood in stool",
    "blood in urine",
    "severe dehydration",
    "rapid swelling",
]

_FOLLOWUP_KEYWORDS = ["follow-up", "follow up", "recheck", "monitor", "repeat test", "chronic", "long-term"]


def _collect_recent_text(memory: List[Dict], limit: int = 4) -> str:
    if not memory:
        return ""
    parts = []
    for turn in memory[-limit:]:
        parts.append(str(turn.get("q") or turn.get("query") or ""))
        parts.append(str(turn.get("r") or turn.get("response") or turn.get("answer") or ""))
    return " ".join(parts).lower()


def _extract_abnormalities(text: str) -> List[str]:
    if not text:
        return []
    hits = []
    for match in re.finditer(r"\b(?:high|low|elevated|decreased|raised|abnormal)\s+[a-z0-9/().\- ]{2,24}", text):
        phrase = match.group(0).strip()
        if phrase and phrase not in hits:
            hits.append(phrase)
    return hits


def _extract_symptoms(text: str) -> List[str]:
    if not text:
        return []
    found = []
    for symptom in _SYMPTOM_KEYWORDS:
        if symptom in text and symptom not in found:
            found.append(symptom)
    return found


def _infer_issue_focus(text: str) -> str:
    combined = text.lower()
    for issue, keywords in _ISSUE_RULES:
        if any(k in combined for k in keywords):
            return issue
    return ""


def _map_issue_to_specialty(issue: str, context_text: str) -> List[str]:
    issue_lower = issue.lower()
    for key, specialties in _SPECIALTY_BY_ISSUE.items():
        if key in issue_lower:
            return specialties

    for issue_key, keywords in _ISSUE_RULES:
        if any(k in context_text for k in keywords):
            return _SPECIALTY_BY_ISSUE.get(issue_key, [])

    return []


@lru_cache(maxsize=1)
def _get_llm() -> ChatGroq:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY is not set. Please configure it for LLM fallback.")
    return ChatGroq(
        groq_api_key=api_key,
        model_name="llama-3.3-70b-versatile",
        temperature=0.2,
    )


def _llm_specialty_fallback(context_text: str) -> str:
    prompt = ChatPromptTemplate.from_template(
        """
You are a medical triage assistant. Based on the context, select the best medical specialty
from the allowed list. Return ONLY the specialty name.

Allowed specialties:
{choices}

Context:
{context}
        """.strip()
    )
    chain = prompt | _get_llm() | StrOutputParser()
    result = chain.invoke({"context": context_text[:1500], "choices": ", ".join(_SPECIALTY_CHOICES)})
    return str(result).strip()


def _normalize_specialty(raw: str) -> str:
    normalized = raw.strip().lower()
    aliases = {
        "gp": "General Physician",
        "general practitioner": "General Physician",
        "primary care": "General Physician",
        "internal medicine": "Internal Medicine",
        "general physician": "General Physician",
        "hematology": "Hematologist",
        "nephrology": "Nephrologist",
        "gastroenterology": "Gastroenterologist",
        "cardiology": "Cardiologist",
        "dermatology": "Dermatologist",
        "pediatrics": "Pediatrician",
        "endocrinology": "Endocrinologist",
        "gynecology": "Gynecologist",
        "orthopedics": "Orthopedician",
        "psychiatry": "Psychiatrist",
        "emergency": "Emergency Medicine",
    }
    if normalized in aliases:
        return aliases[normalized]
    for choice in _SPECIALTY_CHOICES:
        if normalized == choice.lower():
            return choice
    return ""


def _determine_urgency(context_text: str) -> str:
    text = context_text.lower()
    if any(k in text for k in _EMERGENCY_KEYWORDS) or "critical" in text or "life threatening" in text:
        return "emergency"
    if any(k in text for k in _URGENT_KEYWORDS) or "very high" in text or "very low" in text:
        return "urgent within 24h"
    if any(k in text for k in _FOLLOWUP_KEYWORDS):
        return "specialist follow-up"
    return "routine visit"


def _extract_location(text: str) -> str:
    if not text:
        return ""
    zip_match = re.search(r"\b\d{5}(?:-\d{4})?\b", text)
    if zip_match:
        return zip_match.group(0)

    match = re.search(r"\b(?:in|near|around|within)\s+([a-z][a-z\s\.-]{2,})", text, re.IGNORECASE)
    if not match:
        return ""
    location = match.group(1).strip()
    location = re.sub(r"^(me|my)\s+", "", location, flags=re.IGNORECASE)
    location = re.split(r"\b(for|because|with|about)\b", location, maxsplit=1)[0].strip()
    return location


def _needs_location_search(query: str) -> bool:
    q = query.lower()
    return any(p in q for p in ["near me", "nearby", "close by", "closest", "nearby doctor", "hospital near", "close to me", "in my area"])


def _resolve_referral_location(
    query: str,
    extracted_location: str,
    session_gps: tuple | None,
    report_address: str,
    user_typed_city: str,
) -> str | None:
    if session_gps:
        return f"{session_gps[0]},{session_gps[1]}"
    if user_typed_city:
        return user_typed_city
    if extracted_location and extracted_location.strip().lower() != "me":
        return extracted_location
    if report_address:
        return report_address
    env_location = os.getenv("USER_LOCATION")
    if env_location:
        return env_location
    return None


def _format_distance_km(distance_km: float | None) -> str:
    if distance_km is None:
        return ""
    if distance_km < 1:
        return f"{int(round(distance_km * 1000))} m"
    return f"{distance_km:.1f} km"


def _extract_specialty_label(summary: str, fallback: str) -> str:
    if not summary:
        return fallback
    match = re.search(r"Specialty:\s*([A-Za-z0-9\s,/&\-]+)", summary, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return fallback


def _is_coordinate_string(value: str) -> bool:
    return bool(re.match(r"^\s*-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?\s*$", value))


def _normalize_location_label(location: str) -> str:
    cleaned = " ".join(location.strip().split()).rstrip(",.;:")
    if not cleaned:
        return ""
    if _is_coordinate_string(cleaned):
        return cleaned
    if "india" not in cleaned.lower():
        return f"{cleaned}, India"
    return cleaned


def _build_questions(issue: str, specialties: List[str]) -> List[str]:
    issue_lower = issue.lower()
    if "anemia" in issue_lower:
        return [
            "Is iron supplementation needed and what dose is appropriate?",
            "Should a repeat CBC or iron studies be done soon?",
            "Are there dietary changes or bleeding sources to check?",
        ]
    if "kidney" in issue_lower:
        return [
            "What could be causing the kidney function changes?",
            "Do I need repeat creatinine/eGFR or urine tests?",
            "Are any medications or diet changes needed now?",
        ]
    if "infection" in issue_lower:
        return [
            "Do I need additional tests to find the source of infection?",
            "Is antibiotic treatment required?",
            "What warning signs should prompt urgent care?",
        ]
    if "heart" in issue_lower:
        return [
            "Do I need an ECG or cardiac enzyme tests?",
            "Is this safe to monitor at home or should I go to urgent care?",
            "What activity restrictions should I follow?",
        ]
    if "liver" in issue_lower:
        return [
            "What could be causing the elevated liver markers?",
            "Should we repeat liver function tests soon?",
            "Are there medication or alcohol restrictions?",
        ]
    if "diabetes" in issue_lower or "glucose" in issue_lower:
        return [
            "Do I need an HbA1c or fasting glucose test?",
            "What lifestyle or medication changes are needed now?",
            "How often should I monitor blood sugar?",
        ]
    if "mental" in issue_lower:
        return [
            "What treatment options are appropriate right now?",
            "Are there immediate safety steps I should take?",
            "How soon should follow-up be scheduled?",
        ]

    if specialties:
        return [
            "What tests should be repeated or added based on these findings?",
            "Can this be managed by a general physician or should I see a specialist?",
            "What warning signs would require urgent care?",
        ]

    return [
        "What could be causing these symptoms or abnormalities?",
        "What tests should I do next?",
        "When should I seek urgent care?",
    ]


def run_doctor_referral_agent(state: Dict) -> Dict:
    session_id = str(state.get("session_id", "") or "")
    query = str(state.get("query", "") or "")
    memory = state.get("memory", []) or []
    upload_context = state.get("upload_context", {}) or {}

    stored_state = get_session_state(
        session_id,
        keys=[
            "last_medical_issue_focus",
            "last_recommended_specialty",
            "last_doctor_referral_summary",
            "needs_location",
        ],
    )

    recent_text = _collect_recent_text(memory)
    upload_summary = str(upload_context.get("extracted_summary", "") or "").lower()
    uploaded_files = upload_context.get("uploaded_files", []) or []
    if uploaded_files:
        latest_upload = uploaded_files[-1]
        upload_summary = str(latest_upload.get("extracted_summary", "") or upload_summary).lower()

    abnormalities = _extract_abnormalities(" ".join([recent_text, upload_summary, query.lower()]))
    symptoms = _extract_symptoms(" ".join([recent_text, query.lower()]))

    issue_focus = _infer_issue_focus(" ".join([recent_text, upload_summary, query.lower()]))
    if not issue_focus:
        issue_focus = str(stored_state.get("last_medical_issue_focus", "") or "")
    if not issue_focus:
        issue_focus = query if query else "unclear medical concern"

    specialties = _map_issue_to_specialty(issue_focus, " ".join([recent_text, upload_summary, query.lower()]))
    llm_note = ""
    if not specialties:
        try:
            llm_choice = _llm_specialty_fallback(" ".join([recent_text, upload_summary, query.lower()]))
            normalized = _normalize_specialty(llm_choice)
            if normalized:
                specialties = [normalized]
            else:
                specialties = ["General Physician"]
                llm_note = "LLM specialty output unclear; defaulted to General Physician."
        except ValueError as exc:
            specialties = ["General Physician"]
            llm_note = str(exc)

    urgency = _determine_urgency(" ".join([recent_text, upload_summary, query.lower(), " ".join(abnormalities)]))

    location_text = _extract_location(" ".join([query, recent_text]))
    report_address = str(state.get("report_address", "") or upload_context.get("report_address", "") or "")
    location_value = _resolve_referral_location(
        query=query,
        extracted_location=location_text,
        session_gps=state.get("session_gps"),
        report_address=report_address,
        user_typed_city=str(state.get("user_location", "") or ""),
    )

    if location_value and str(location_value).strip().lower() == "me":
        location_value = None

    needs_location_flag = str(stored_state.get("needs_location", "")).lower() in {"true", "1", "yes"}

    if not location_value:
        if session_id:
            save_session_state(session_id, "needs_location", True)
        message = (
            "To find doctors near you, please share your city (e.g. 'Patna, Bihar') "
            "or enable location access."
        )
        if needs_location_flag:
            message = "Location still missing. Use the sidebar to set your city or enable location access."
        return {
            "result": message,
            "needs_location": True,
        }

    location_value = _normalize_location_label(str(location_value))
    if not location_value:
        if session_id:
            save_session_state(session_id, "needs_location", True)
        return {
            "result": "Please provide your city (e.g. 'Patna, Bihar') to find nearby doctors.",
            "needs_location": True,
        }
    logger.info("Doctor referral location resolved | location=%s", location_value)

    search_results = []
    search_error = ""
    primary_specialty = specialties[0] if specialties else "General Physician"

    try:
        search_results = find_nearby_providers(primary_specialty, location=location_value, max_results=5)
    except RuntimeError as exc:
        logger.error("Provider lookup failed: %s", exc)
        search_error = str(exc)

    if not search_results:
        fallback_queries = ["hospital", "clinic", "general physician"]
        for fallback in fallback_queries:
            try:
                search_results = find_nearby_providers(fallback, location=location_value, max_results=5)
                if search_results:
                    break
            except RuntimeError as exc:
                logger.error("Provider lookup failed on fallback query %s: %s", fallback, exc)
                search_error = str(exc)

    if session_id:
        save_session_state(session_id, "needs_location", False)
    logger.info("Doctor referral providers returned | count=%s", len(search_results))

    what_to_tell = []
    if symptoms:
        what_to_tell.append(f"Symptoms: {', '.join(symptoms)}")
    if abnormalities:
        what_to_tell.append(f"Abnormalities noted: {', '.join(abnormalities)}")
    if upload_context.get("last_uploaded_file"):
        what_to_tell.append(f"Relevant report: {upload_context.get('last_uploaded_file')}")

    if not what_to_tell:
        what_to_tell.append("Primary concern described in recent messages.")

    questions = _build_questions(issue_focus, specialties)

    doctor_lines = []
    if search_results:
        for idx, doc in enumerate(search_results[:5], start=1):
            name = doc.get("name", "Nearby provider")
            provider_type = doc.get("provider_type", "")
            location = doc.get("location", "")
            distance_km = doc.get("distance_km")
            distance_label = _format_distance_km(distance_km)
            summary = doc.get("summary", "")
            specialty_label = _extract_specialty_label(summary, provider_type or "Medical Provider")
            line = f"{idx}. {name} — {specialty_label}"
            if not location and location_value and not _is_coordinate_string(location_value):
                location = location_value
            line_parts = [part for part in [location, distance_label] if part]
            if line_parts:
                line += "\n   " + " — ".join(line_parts)
            if summary:
                line += f"\n   {summary}"
            doctor_lines.append(line)

    summary_lines = [
        f"Current concern: {issue_focus}",
        f"Possible specialty: {', '.join(specialties) if specialties else 'General Physician'}",
        f"Urgency: {urgency}",
        "What to tell doctor: " + " | ".join(what_to_tell),
        "Questions to ask:",
    ]
    summary_lines.extend([f"{idx}. {q}" for idx, q in enumerate(questions, start=1)])

    summary_lines.append("Nearest options:")
    if doctor_lines:
        summary_lines.extend(doctor_lines)
    else:
        fallback_specialty = " / ".join(specialties[:2]) if specialties else "General Physician / Internal Medicine"
        summary_lines.append(
            "No nearby providers could be found automatically. "
            "Please visit the nearest government hospital or general clinic in your area."
        )
        summary_lines.append(f"1. Nearest government hospital — {fallback_specialty}")

    if llm_note:
        summary_lines.append(f"Note: {llm_note}")

    summary = "\n".join(summary_lines).strip()

    if session_id:
        save_session_state(session_id, "last_recommended_specialty", ", ".join(specialties))
        save_session_state(session_id, "last_doctor_referral_summary", summary)
        save_session_state(session_id, "last_medical_issue_focus", issue_focus)

    logger.info(
        "Doctor referral agent completed | issue=%s specialty=%s urgency=%s location=%s",
        issue_focus,
        specialties,
        urgency,
        location_text,
    )

    return {
        "result": summary,
        "specialties": specialties,
        "urgency": urgency,
        "issue_focus": issue_focus,
        "location": location_text,
    }
