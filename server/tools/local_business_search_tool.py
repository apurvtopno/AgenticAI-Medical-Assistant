"""
Local Business Search Tool - location-aware search for doctors/hospitals using Tavily.
"""

import os
import re
import textwrap
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv

from logger import logger

try:
    from tavily import TavilyClient
    TAVILY_AVAILABLE = True
except ImportError:
    TAVILY_AVAILABLE = False
    logger.warning("Tavily package not installed. Run: pip install tavily-python")

_TAVILY_CLIENT = None


env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=env_path)


# ── Constants ─────────────────────────────────────────────────────────────────

# Keywords that indicate a result is a genuine provider page, not a blog/ad.
_PROVIDER_KEYWORDS = [
    "hospital",
    "clinic",
    "doctor",
    "physician",
    "medical",
    "health",
    "centre",
    "center",
    "care",
    "specialist",
    "surgery",
    "practice",
    "infirmary",
    "polyclinic",
]

# Domains that are appointment aggregators or generic directories — not
# direct provider pages. Results from these are lower-confidence.
_AGGREGATOR_DOMAINS = [
    "practo.com",
    "zocdoc.com",
    "healthgrades.com",
    "webmd.com",
    "vitals.com",
    "ratemds.com",
    "doximity.com",
    "justdial.com",
    "sulekha.com",
]

# Provider-type inference: map title/snippet keywords → human-readable label.
_TYPE_HINTS: List[tuple[str, str]] = [
    ("hospital",    "Hospital"),
    ("clinic",      "Clinic"),
    ("centre",      "Medical Centre"),
    ("center",      "Medical Centre"),
    ("polyclinic",  "Polyclinic"),
    ("nursing home","Nursing Home"),
    ("specialist",  "Specialist Practice"),
    ("surgery",     "GP Surgery"),
    ("pharmacy",    "Pharmacy"),
]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _normalize_query(query: str) -> str:
    """
    Improve raw query into a search-optimised form.
    'hematologist' → 'best hematologist doctor'
    Already-normalised queries (contain 'doctor', 'hospital', etc.) are left
    unchanged to avoid double-prefixing.
    """
    q = query.strip().lower()
    if any(kw in q for kw in ("doctor", "hospital", "clinic", "physician", "specialist")):
        return query.strip()
    return f"best {query.strip()} doctor"


def _get_tavily_client() -> TavilyClient:
    global _TAVILY_CLIENT
    if _TAVILY_CLIENT is None:
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            raise RuntimeError("LOCAL_SEARCH_ERROR: Missing Tavily API key")
        _TAVILY_CLIENT = TavilyClient(api_key=api_key)
    return _TAVILY_CLIENT


def _is_provider_domain(url: str) -> bool:
    if not url:
        return False
    try:
        hostname = urlparse(url).netloc.lower()
    except ValueError:
        return False
    hostname = hostname.replace("www.", "")
    if not hostname:
        return False
    return any(kw in hostname for kw in ("hospital", "clinic", "doctor", "physician", "medical", "health"))


def _is_valid_provider(title: str, url: str, snippet: str) -> bool:
    """
    Return True if the result looks like a genuine provider page rather than
    a blog, ad, or generic article.
    """
    title_lower = title.lower()
    snippet_lower = snippet.lower()
    is_aggregator = any(dom in url.lower() for dom in _AGGREGATOR_DOMAINS)
    strong = any(kw in title_lower for kw in ["hospital", "clinic", "doctor", "physician"]) or _is_provider_domain(url)
    weak = any(kw in snippet_lower for kw in _PROVIDER_KEYWORDS)

    if strong:
        return True
    if weak and not is_aggregator:
        return True
    return False


def _confidence(title: str, url: str, snippet: str) -> str:
    """
    Return 'high', 'medium', or 'low' based on result signals.
    - high   : direct provider page (provider keyword in title/url, not aggregator)
    - medium : aggregator listing or keyword only in snippet
    - low    : keyword match is weak or indirect
    """
    title_url = f"{title} {url}".lower()
    is_aggregator = any(dom in url.lower() for dom in _AGGREGATOR_DOMAINS)
    in_title_url = any(kw in title_url for kw in _PROVIDER_KEYWORDS)

    if in_title_url and not is_aggregator:
        return "high"
    if is_aggregator or any(kw in snippet.lower() for kw in _PROVIDER_KEYWORDS):
        return "medium"
    return "low"


def _provider_type(title: str, snippet: str) -> str:
    """
    Infer a human-readable provider type from title and snippet text.
    Falls back to 'Medical Provider' when no hint matches.
    """
    combined = f"{title} {snippet}".lower()
    for keyword, label in _TYPE_HINTS:
        if keyword in combined:
            return label
    return "Medical Provider"


def _location_hint(snippet: str, title: str) -> str:
    """
    Extract a short location hint from snippet/title if present.
    Returns empty string when nothing useful is found.
    """
    # Very lightweight heuristic: look for capitalised words after
    # common location prepositions.
    match = re.search(
        r"\b(?:in|at|near|located in|serving)\s+([A-Z][a-zA-Z\s,]{2,40})",
        f"{title} {snippet}",
    )
    if match:
        return match.group(1).strip().rstrip(",")
    return ""


# ── Public API ────────────────────────────────────────────────────────────────

def local_business_search(
    query: str,
    location: Optional[str] = None,
    max_results: int = 5,
    min_confidence: str = "low",
) -> List[Dict[str, str]]:
    """
    Perform a location-aware provider search and return structured results.

    Args:
        query:          Medical specialty or provider type to search for.
                        e.g. "hematologist", "paediatric cardiologist"
        location:       City/area string, or None / "user" to omit location
                        narrowing. Pass the resolved city name when the user
                        says "near me"; the caller is responsible for resolving
                        the user's actual location before calling this function.
        max_results:    Maximum number of raw Tavily results to request.
        min_confidence: Filter threshold — "high", "medium", or "low".
                        "low" returns all valid provider results (default).
                        "high" returns only direct provider pages.

    Returns:
        List of dicts, each with keys:
            name, url, snippet, provider_type, location_hint, confidence
        or a single-item list with an "error" key on failure.
    """
    if not TAVILY_AVAILABLE:
        return [{"error": "LOCAL_SEARCH_ERROR: Tavily not installed. Run: pip install tavily-python"}]

    # ── Build search query ────────────────────────────────────────────────────
    normalized = _normalize_query(query)

    # Only append location when it's a real place string.
    # Callers pass location="user" or None to indicate "near me without a
    # resolved address" — in that case we omit location narrowing rather than
    # searching for the literal string "user".
    if location and location.strip().lower() not in ("", "user"):
        search_query = f"{normalized} near {location.strip()}"
    else:
        search_query = normalized

    logger.info("Local business search | query=%s location=%r", search_query, location)

    # ── Tavily call ───────────────────────────────────────────────────────────
    try:
        client = _get_tavily_client()
        response = client.search(
            query=search_query,
            search_depth="advanced",
            max_results=max_results,
        )
        logger.info("Local business search | raw_results=%s", len((response or {}).get("results") or []))
    except RuntimeError as exc:
        logger.exception("Tavily client init failed")
        return [{"error": str(exc)}]
    except Exception as exc:
        logger.exception("Tavily search failed")
        return [{"error": "LOCAL_SEARCH_ERROR: Failed to fetch provider results"}]

    raw_results = (response or {}).get("results") or []
    if not raw_results:
        logger.info("Local business search returned no results")
        return []

    # ── Confidence filter rank ────────────────────────────────────────────────
    _rank = {"high": 2, "medium": 1, "low": 0}
    if min_confidence not in _rank:
        raise ValueError(
            f"min_confidence must be one of {list(_rank.keys())}, got {min_confidence!r}"
        )
    threshold = _rank[min_confidence]
    logger.debug("Local business search | confidence_threshold=%s", min_confidence)

    # ── Structure and filter results ──────────────────────────────────────────
    structured: List[Dict[str, str]] = []

    filtered_non_provider = 0
    filtered_confidence = 0

    for item in raw_results:
        title   = str(item.get("title",   "")).strip()
        url     = str(item.get("url",     "")).strip()
        snippet = str(item.get("content", "")).strip()

        if not title and not url:
            continue

        if not _is_valid_provider(title, url, snippet):
            filtered_non_provider += 1
            logger.debug("Filtered non-provider result: %r", title)
            continue

        conf = _confidence(title, url, snippet)
        if _rank.get(conf, 0) < threshold:
            filtered_confidence += 1
            logger.debug("Filtered low-confidence result (%s): %r", conf, title)
            continue

        structured.append({
            "name":          title or "Nearby provider",
            "url":           url,
            "snippet":       textwrap.shorten(snippet, width=280, placeholder="...") if snippet else "",
            "provider_type": _provider_type(title, snippet),
            "location_hint": _location_hint(snippet, title),
            "confidence":    conf,
        })

    logger.info(
        "Local business search | valid_results=%s filtered_non_provider=%s filtered_confidence=%s",
        len(structured),
        filtered_non_provider,
        filtered_confidence,
    )
    return structured
