"""
Local Provider Search Tool - nearby provider search without paid APIs.
Uses OpenStreetMap Nominatim + Overpass to find real clinics/hospitals/doctors.
"""

import math
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import requests
from dotenv import load_dotenv

from logger import logger
from tools.local_business_search_tool import local_business_search

env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=env_path)

_PROVIDER_AMENITIES = ("hospital", "clinic", "doctors")
_PROVIDER_HEALTHCARE = ("hospital", "clinic", "doctor")
_RADIUS_STEPS = (3000, 5000, 10000, 20000)
_RATE_LIMIT_SECONDS = 1.0
_BACKOFF_STEPS = (1.0, 3.0, 5.0)
_RATE_LOCK = threading.Lock()
_LAST_REQUEST_TS = 0.0
_OVERPASS_PRIMARY_URL = "https://overpass-api.de/api/interpreter"
_OVERPASS_FALLBACK_URL = "https://overpass.kumi.systems/api/interpreter"
_OVERPASS_TOTAL_TIMEOUT = 8.0
_TAVILY_STRONG_KEYWORDS = ("hospital", "clinic", "doctor", "medical")
_TAVILY_EXCLUDE_KEYWORDS = ("blog", "news", "article", "pharmacy")

_SPECIALTY_SYNONYMS = {
    "hematologist": ["hematology", "hematologist"],
    "nephrologist": ["nephrology", "nephrologist", "kidney"],
    "gastroenterologist": ["gastroenterology", "gastroenterologist", "liver", "gi"],
    "cardiologist": ["cardiology", "cardiologist", "heart"],
    "dermatologist": ["dermatology", "dermatologist", "skin"],
    "pediatrician": ["pediatrics", "paediatrics", "pediatric", "child"],
    "endocrinologist": ["endocrinology", "endocrinologist", "diabetes", "thyroid"],
    "gynecologist": ["gynecology", "gynaecology", "obgyn", "women"],
    "orthopedician": ["orthopedics", "orthopaedics", "orthopedic", "bone", "joint"],
    "psychiatrist": ["psychiatry", "psychiatrist", "mental"],
    "internal medicine": ["internal medicine", "physician", "medical"],
    "general physician": ["general physician", "general practitioner", "family doctor", "gp"],
}


@dataclass(frozen=True)
class ProviderLocation:
    lat: float
    lon: float
    label: str


@dataclass
class ProviderInternal:
    name: str
    provider_type: str
    location: str
    distance_km: Optional[float]
    priority: int
    match_score: int
    summary: str


def _normalize_query(query: str) -> str:
    q = query.strip()
    if not q:
        return ""
    lower = q.lower()
    if any(k in lower for k in ["doctor", "physician", "clinic", "hospital", "specialist"]):
        return q
    return f"{q} doctor"


def _extract_specialty_terms(query: str) -> List[str]:
    lower = query.lower()
    for key, terms in _SPECIALTY_SYNONYMS.items():
        if key in lower or any(term in lower for term in terms):
            return terms
    return []


def _rate_limited_request(method: str, url: str, raise_for_status: bool = True, **kwargs) -> requests.Response:
    global _LAST_REQUEST_TS
    for attempt, backoff in enumerate(_BACKOFF_STEPS, start=1):
        with _RATE_LOCK:
            now = time.time()
            elapsed = now - _LAST_REQUEST_TS
            if elapsed < _RATE_LIMIT_SECONDS:
                time.sleep(_RATE_LIMIT_SECONDS - elapsed)
            _LAST_REQUEST_TS = time.time()
        try:
            response = requests.request(method, url, **kwargs)
            if raise_for_status and not response.ok:
                raise requests.RequestException(f"HTTP {response.status_code}")
            return response
        except requests.RequestException as exc:
            logger.warning("Rate-limited request failed | attempt=%s error=%s", attempt, exc)
            if attempt >= len(_BACKOFF_STEPS):
                raise
            time.sleep(backoff)
    raise requests.RequestException("Request failed after retries")


def _geocode_location(location_text: str) -> Optional[ProviderLocation]:
    try:
        response = _rate_limited_request(
            "GET",
            "https://nominatim.openstreetmap.org/search",
            params={"q": location_text, "format": "json", "limit": 1},
            headers={"User-Agent": "medicalAssistant-provider-locator"},
            timeout=12,
        )
        data = response.json() if response.ok else []
        if data:
            label = data[0].get("display_name") or location_text
            return ProviderLocation(float(data[0]["lat"]), float(data[0]["lon"]), label)
    except requests.RequestException as exc:
        logger.error("Nominatim geocode failed: %s", exc, exc_info=True)
    return None


def _resolve_user_location() -> Optional[ProviderLocation]:
    lat_env = os.getenv("USER_LATITUDE") or os.getenv("USER_LAT")
    lon_env = os.getenv("USER_LONGITUDE") or os.getenv("USER_LONG")
    label_env = os.getenv("USER_LOCATION") or os.getenv("CLIENT_LOCATION")
    if lat_env and lon_env:
        try:
            label = label_env or "User coordinates"
            return ProviderLocation(float(lat_env), float(lon_env), label)
        except ValueError:
            logger.error("Invalid USER_LAT/LONG format")
    if label_env:
        return _geocode_location(label_env)
    return None


def _parse_coordinates(location: str) -> Optional[ProviderLocation]:
    match = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", location)
    if not match:
        return None
    try:
        return ProviderLocation(float(match.group(1)), float(match.group(2)), "User coordinates")
    except ValueError:
        return None


def _is_invalid_location(location: Optional[str]) -> bool:
    if location is None:
        return True
    text = str(location).strip().lower()
    return text in {"", "me"}


def _normalize_location_text(location: str) -> str:
    cleaned = " ".join(str(location).strip().split())
    cleaned = cleaned.rstrip(",.;:")
    if not cleaned:
        return cleaned
    if _parse_coordinates(cleaned):
        return cleaned
    lower = cleaned.lower()
    if "india" not in lower:
        cleaned = f"{cleaned}, India"
    return cleaned


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    c = 2 * math.asin(math.sqrt(a))
    return radius * c


def _provider_type(tags: Dict[str, str], name: str) -> str:
    amenity = tags.get("amenity", "")
    healthcare = tags.get("healthcare", "")
    combined = f"{amenity} {healthcare} {name}".lower()
    if "hospital" in combined:
        return "Hospital"
    if "clinic" in combined:
        return "Clinic"
    if "doctor" in combined or "doctors" in combined or "physician" in combined:
        return "Doctor"
    return "Medical Provider"


def _type_priority(provider_type: str) -> int:
    if provider_type == "Hospital":
        return 0
    if provider_type == "Clinic":
        return 1
    if provider_type == "Doctor":
        return 2
    return 3


def _format_location(tags: Dict[str, str]) -> str:
    street = tags.get("addr:street")
    house = tags.get("addr:housenumber")
    suburb = tags.get("addr:suburb") or tags.get("addr:neighbourhood")
    city = tags.get("addr:city") or tags.get("addr:town") or tags.get("addr:village")
    state = tags.get("addr:state")
    parts = []
    if street:
        if house:
            parts.append(f"{house} {street}")
        else:
            parts.append(street)
    if suburb:
        parts.append(suburb)
    if city:
        parts.append(city)
    elif state:
        parts.append(state)
    return ", ".join(parts)


def _build_summary(tags: Dict[str, str]) -> str:
    specialty = tags.get("healthcare:speciality") or tags.get("speciality") or ""
    operator = tags.get("operator") or ""
    parts = []
    if specialty:
        parts.append(f"Specialty: {specialty}")
    if operator:
        parts.append(f"Operator: {operator}")
    return " · ".join(parts)

def _normalize_tavily_query(query: str, location_label: str) -> str:
    base = query.strip()
    if not base:
        base = "doctor"
    location = _normalize_location_text(location_label)
    return f"best {base} doctor clinic hospital near {location}"


def _is_strong_provider_signal(title: str, snippet: str) -> bool:
    title_lower = title.lower()
    snippet_lower = snippet.lower()
    strong = any(k in title_lower for k in _TAVILY_STRONG_KEYWORDS)
    weak = any(k in snippet_lower for k in _TAVILY_STRONG_KEYWORDS)
    return strong or weak


def _is_irrelevant_tavily_result(title: str, snippet: str) -> bool:
    combined = f"{title} {snippet}".lower()
    return any(bad in combined for bad in _TAVILY_EXCLUDE_KEYWORDS)


def _fallback_business_search(query: str, location_label: str, max_results: int) -> List[Dict[str, str]]:
    normalized_query = _normalize_tavily_query(query, location_label)
    try:
        results = local_business_search(
            query=normalized_query,
            location=None,
            max_results=max_results,
            min_confidence="low",
        )
    except Exception as exc:
        logger.error("Tavily fallback failed: %s", exc, exc_info=True)
        return []

    providers: List[Dict[str, str]] = []
    for item in results:
        if "error" in item:
            logger.warning("Tavily fallback returned error: %s", item.get("error"))
            continue
        name = item.get("name", "").strip()
        if not name:
            continue
        snippet = item.get("snippet", "")
        if _is_irrelevant_tavily_result(name, snippet):
            continue
        if not _is_strong_provider_signal(name, snippet):
            continue
        providers.append(
            {
                "name": name,
                "provider_type": item.get("provider_type", "Medical Provider"),
                "location": item.get("location_hint", "") or location_label,
                "distance_km": None,
                "summary": snippet,
            }
        )
    logger.info("Provider locator | Tavily fallback results=%s", len(providers))
    return providers


def _overpass_query(
    lat: float,
    lon: float,
    radius_m: int,
    amenities: Optional[Iterable[str]] = None,
    healthcare: Optional[Iterable[str]] = None,
) -> tuple[List[Dict], str]:
    amenity_regex = "|".join(amenities or _PROVIDER_AMENITIES)
    healthcare_regex = "|".join(healthcare or _PROVIDER_HEALTHCARE)
    query = f"""
    [out:json][timeout:25];
    (
      node["amenity"~"{amenity_regex}"](around:{radius_m},{lat},{lon});
      way["amenity"~"{amenity_regex}"](around:{radius_m},{lat},{lon});
      relation["amenity"~"{amenity_regex}"](around:{radius_m},{lat},{lon});
      node["healthcare"~"{healthcare_regex}"](around:{radius_m},{lat},{lon});
      way["healthcare"~"{healthcare_regex}"](around:{radius_m},{lat},{lon});
      relation["healthcare"~"{healthcare_regex}"](around:{radius_m},{lat},{lon});
    );
    out center tags 20;
    """
    try:
        response = _rate_limited_request(
            "POST",
            _OVERPASS_PRIMARY_URL,
            data=query,
            headers={"User-Agent": "medicalAssistant-provider-locator"},
            timeout=25,
            raise_for_status=False,
        )
        if response.status_code in {429, 504}:
            logger.warning("Overpass primary throttled (%s). Switching fallback.", response.status_code)
            response = _rate_limited_request(
                "POST",
                _OVERPASS_FALLBACK_URL,
                data=query,
                headers={"User-Agent": "medicalAssistant-provider-locator"},
                timeout=25,
                raise_for_status=False,
            )
            data = response.json() if response.ok else {}
            return data.get("elements") or [], "fallback"
        if not response.ok:
            logger.warning("Overpass primary error status=%s", response.status_code)
            return [], "primary"
        data = response.json() if response.ok else {}
        return data.get("elements") or [], "primary"
    except requests.RequestException as exc:
        logger.error("Overpass search failed: %s", exc, exc_info=True)
        raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers") from exc


def _build_provider_list(
    raw_results: List[Dict],
    base_location: ProviderLocation,
    specialty_terms: List[str],
) -> List[ProviderInternal]:
    providers: List[ProviderInternal] = []
    specialty_terms_lower = [t.lower() for t in specialty_terms]

    for item in raw_results:
        tags = item.get("tags") or {}
        name = str(tags.get("name") or "").strip()
        if not name:
            continue
        provider_type = _provider_type(tags, name)
        location_hint = _format_location(tags) or base_location.label
        summary = _build_summary(tags)
        element_lat = item.get("lat") or (item.get("center") or {}).get("lat")
        element_lon = item.get("lon") or (item.get("center") or {}).get("lon")
        distance_km = None
        if element_lat is not None and element_lon is not None:
            try:
                distance_km = _haversine_km(
                    base_location.lat,
                    base_location.lon,
                    float(element_lat),
                    float(element_lon),
                )
            except (TypeError, ValueError):
                distance_km = None

        name_lower = name.lower()
        specialty_match = False
        if specialty_terms_lower:
            specialty_match = any(term in name_lower for term in specialty_terms_lower)
            if not specialty_match:
                speciality_tag = (tags.get("healthcare:speciality") or tags.get("speciality") or "").lower()
                specialty_match = any(term in speciality_tag for term in specialty_terms_lower)

        providers.append(
            ProviderInternal(
                name=name,
                provider_type=provider_type,
                location=location_hint,
                distance_km=distance_km,
                priority=_type_priority(provider_type),
                match_score=1 if specialty_match else 0,
                summary=summary,
            )
        )

    return providers


def _sort_providers(providers: List[ProviderInternal]) -> List[ProviderInternal]:
    return sorted(
        providers,
        key=lambda p: (
            p.priority,
            -p.match_score,
            p.distance_km if p.distance_km is not None else float("inf"),
        ),
    )


def _resolve_location_input(location: str) -> ProviderLocation:
    if _is_invalid_location(location):
        logger.error("Provider locator | invalid location input")
        raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers")
    if location.strip().lower() == "user":
        resolved = _resolve_user_location()
        if not resolved:
            logger.error("Provider locator | user location unavailable")
            raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers")
        return resolved

    parsed = _parse_coordinates(location)
    if parsed:
        return parsed

    resolved = _geocode_location(location)
    if resolved:
        return resolved

    logger.error("Provider locator | could not resolve location=%s", location)
    raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers")


def find_nearby_providers(query: str, location: str = "user", max_results: int = 5) -> List[Dict[str, str]]:
    """
    Find nearby providers using open, non-paid data sources.

    Returns provider objects with:
      name, provider_type, location, distance_km, summary
    """
    normalized = _normalize_query(query)
    if not normalized:
        logger.error("Provider locator | empty query")
        raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers")
    if _is_invalid_location(location):
        logger.error("Provider locator | invalid location input")
        raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers")

    try:
        location_input = location
        if location_input and str(location_input).strip().lower() not in {"user"}:
            location_input = _normalize_location_text(location_input)
        logger.info("Provider locator | normalized_location=%s", location_input)

        base_location = _resolve_location_input(location_input)
        logger.info(
            "Provider locator | location resolved label=%s lat=%.6f lon=%.6f",
            base_location.label,
            base_location.lat,
            base_location.lon,
        )

        specialty_terms = _extract_specialty_terms(normalized)
        raw_results: List[Dict] = []
        radius_used = None
        api_used = ""
        start_time = time.time()

        osm_failed = False
        for radius in _RADIUS_STEPS:
            if time.time() - start_time > _OVERPASS_TOTAL_TIMEOUT:
                logger.warning("Provider locator | timeout exceeded, switching to Tavily")
                osm_failed = True
                break
            try:
                raw_results, api_used = _overpass_query(base_location.lat, base_location.lon, radius)
            except RuntimeError as exc:
                logger.error("Provider locator | Overpass error: %s", exc)
                osm_failed = True
                break
            if time.time() - start_time > _OVERPASS_TOTAL_TIMEOUT:
                logger.warning("Provider locator | timeout exceeded after Overpass call, switching to Tavily")
                osm_failed = True
                break
            logger.info(
                "Provider locator | api=%s radius=%s results=%s",
                api_used,
                radius,
                len(raw_results),
            )
            if raw_results:
                radius_used = radius
                break

        if not raw_results and not osm_failed:
            logger.info("Provider locator | fallback=hospital")
            for radius in _RADIUS_STEPS:
                if time.time() - start_time > _OVERPASS_TOTAL_TIMEOUT:
                    logger.warning("Provider locator | timeout exceeded during fallback, switching to Tavily")
                    osm_failed = True
                    break
                try:
                    raw_results, api_used = _overpass_query(
                        base_location.lat,
                        base_location.lon,
                        radius,
                        amenities=("hospital",),
                        healthcare=("hospital",),
                    )
                except RuntimeError as exc:
                    logger.error("Provider locator | Overpass fallback error: %s", exc)
                    osm_failed = True
                    break
                if time.time() - start_time > _OVERPASS_TOTAL_TIMEOUT:
                    logger.warning("Provider locator | timeout exceeded after fallback call, switching to Tavily")
                    osm_failed = True
                    break
                logger.info(
                    "Provider locator | api=%s fallback_radius=%s results=%s",
                    api_used,
                    radius,
                    len(raw_results),
                )
                if raw_results:
                    radius_used = radius
                    break

        if osm_failed or not raw_results:
            logger.warning("Provider locator | OSM failed or empty, falling back to Tavily")
            fallback = _fallback_business_search(normalized, base_location.label, max_results)
            if fallback:
                logger.info("Provider locator | fallback_used=Tavily count=%s", len(fallback))
                return fallback
            raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers")

        providers = _build_provider_list(raw_results, base_location, specialty_terms)
        if not providers:
            logger.error("Provider locator | providers empty after parsing")
            raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers")

        providers = _sort_providers(providers)
        logger.info(
            "Provider locator | selected=%s radius_used=%s api=%s",
            min(len(providers), max_results),
            radius_used,
            api_used,
        )

        return [
            {
                "name": provider.name,
                "provider_type": provider.provider_type,
                "location": provider.location,
                "distance_km": provider.distance_km,
                "summary": provider.summary,
            }
            for provider in providers[:max_results]
        ]
    except RuntimeError:
        raise
    except Exception as exc:
        logger.error("Provider locator unexpected failure: %s", exc, exc_info=True)
        raise RuntimeError("PROVIDER_LOCATOR_ERROR: Failed to fetch nearby providers") from exc
