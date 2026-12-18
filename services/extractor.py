"""Rule-based claim field extraction for KisanVaani.

Extracts crop, damage, village, date, and affected area from farmer messages.
Returns: {"crop":"", "damage":"", "village":"", "date":"", "area":"", "missing":[], "confidence":0-1}
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

CROP_KEYWORDS: dict[str, tuple[str, ...]] = {
    "sugarcane": ("ganna", "ganne", "ganne ki", "sugarcane", "गन्ना", "गन्ने", "गन्ने की", "చెరకు", "கரும்பு", "আখ", "ऊस"),
    "wheat": ("gehu", "gehun", "wheat", "गेहूँ", "गेहूं", "गेहू", "గోధుమ", "கோதுமை", "গম", "गहू"),
    "rice": ("dhan", "dhaan", "chawal", "rice", "paddy", "धान", "चावल", "వరి", "அரிசி", "ধান", "तांदूळ"),
    "cotton": ("kapas", "cotton", "कपास", "పత్తి", "பருத்தி", "তুলা", "कापूस"),
    "maize": ("makka", "makkaa", "maize", "corn", "मक्का", "మొక్కజొన్న", "சோளம்", "ভুট্টা", "मका"),
    "potato": ("aloo", "aaloo", "potato", "आलू", "బంగాళాదుంప", "உருளைக்கிழங்கு", "আলু", "बटाटा"),
    "onion": ("pyaz", "pyaaz", "onion", "प्याज़", "प्याज", "ఉల్లిపాయ", "வெங்காயம்", "পেঁয়াজ", "कांदा"),
}

DAMAGE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "rain": ("barish", "baarish", "rain", "flood", "baadh", "baarh", "paani", "jalbharav", "बारिश", "बाढ़", "पानी",
             "వర్షం", "மழை", "বৃষ্টি", "पाऊस"),
    "drought": ("sukhna", "sukha", "drought", "sookha", "सूखा", "सुखा",
                "కరువు", "வறட்சி", "খরা", "दुष्काळ"),
    "pest": ("keede", "keeda", "keet", "pest", "insect", "kida", "कीड़े", "कीड़ा", "कीट",
             "కీటకాలు", "பூச்சிகள்", "কীটপতঙ্গ", "कीडे"),
    "fire": ("aag", "fire", "jal gaya", "jal gaye", "आग", "అగ్ని", "தீ", "আগুন", "आग"),
    "storm": ("toofan", "andhi", "storm", "cyclone", "तूफ़ान", "तूफान", "आंधी", "తుఫాను", "புயல்", "ঝড়", "वादळ"),
    "hail": ("ole", "ola", "hail", "hailstorm", "ओले", "ओला", "వడగళ్ళు", "கల்மழை", "শিলাবৃষ্টি", "गारपीट"),
}

VILLAGE_CUES = (
    "village", "gaon", "gaav", "gram", "in", "mein", "me",
    "ఊరు", "గ్రామం", "ஊர்", "கிராமம்", "গ্রাম", "গাঁও", "गाव", "गाँव", "गांव", "ग्राम",
)


REQUIRED_FIELDS = ["crop", "damage", "village", "date", "area"]


def extract_fields(text: str) -> dict[str, Any]:
    """Extract claim fields from text using deterministic rules."""
    raw = (text or "").strip()
    normalized = " ".join(raw.lower().split())
    logger.info("Extracting fields from text_len=%s", len(normalized))

    crop = _match_keyword(normalized, CROP_KEYWORDS)
    damage = _match_keyword(normalized, DAMAGE_KEYWORDS)
    village = _extract_village(raw, normalized)
    date = _extract_date(normalized)
    area = _extract_area(normalized)

    fields = {
        "crop": crop or "",
        "damage": damage or "",
        "village": village or "",
        "date": date or "",
        "area": area or "",
    }
    missing = [k for k in REQUIRED_FIELDS if not fields[k]]
    confidence = round((len(REQUIRED_FIELDS) - len(missing)) / len(REQUIRED_FIELDS), 2)
    result = {**fields, "missing": missing, "confidence": confidence}
    logger.info("Extraction result: %s", result)
    return result


def _match_keyword(text: str, mapping: dict[str, tuple[str, ...]]) -> str | None:
    """Return canonical name for the first matching keyword group."""
    for canonical, keywords in mapping.items():
        for kw in keywords:
            pattern = r"(?<![a-zA-Z0-9])" + re.escape(kw.lower()) + r"(?![a-zA-Z0-9])"
            if re.search(pattern, text, flags=re.IGNORECASE):
                return canonical
    return None


def _extract_village(raw: str, normalized: str) -> str | None:
    """Extract village/location using cues in supported languages."""
    for cue in VILLAGE_CUES:
        pattern = rf"(?<!\w){re.escape(cue)}(?!\w)\s+([^,.!?\n]{{1,60}})"
        match = re.search(pattern, raw, flags=re.IGNORECASE)
        if not match:
            continue
        candidate = _clean_location(match.group(1))
        if candidate:
            return candidate
    return None


def _clean_location(value: str) -> str | None:
    """Clean a location candidate by trimming trailing noise."""
    cleaned = re.split(
        r"[,.!?]|(?:\bke\b|\bki\b|\bmein\b|\bme\b|\bse\b|\bpar\b|\bon\b|\band\b)",
        value, maxsplit=1,
    )[0]
    cleaned = re.split(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", cleaned, maxsplit=1)[0]
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
    if not cleaned:
        return None
    # Avoid capturing common non-location words
    stop = {"fasal", "crop", "barish", "rain", "flood", "aaj", "kal", "today", "yesterday"}
    if cleaned.lower() in stop:
        return None
    return cleaned[:40].title()


def _extract_date(normalized: str) -> str | None:
    """Extract date as DD/MM/YYYY from explicit formats or relative words."""
    # Accept 12/11/2026, 12-11-26, 12.11.2026, and even 12/11 (current year).
    explicit = re.search(r"\b(\d{1,2})\s*[/\-.]\s*(\d{1,2})(?:\s*[/\-.]\s*(\d{2,4}))?\b", normalized)
    if not explicit:
        # Also accept spaced dates like "12 11 2026".
        explicit = re.search(r"\b(\d{1,2})\s+(\d{1,2})\s+(\d{2,4})\b", normalized)
    if explicit:
        year = explicit.group(3) or str(datetime.now().year)
        return _format_date(explicit.group(1), explicit.group(2), year)

    today = datetime.now().date()
    if re.search(r"(?<![a-zA-Z])(?:aaj|आज)(?![a-zA-Z])|\btoday\b", normalized):
        return today.strftime("%d/%m/%Y")
    if re.search(r"(?<![a-zA-Z])(?:kal|कल)(?![a-zA-Z])|\byesterday\b", normalized):
        return (today - timedelta(days=1)).strftime("%d/%m/%Y")
    return None


AREA_UNIT_PATTERNS = (
    (r"(?:ekad|ekar|acre(?:s)?)", "acre"),
    (r"(?:hectare(?:s)?|ha\b)", "hectare"),
    (r"(?:bigha)", "bigha"),
    (r"(?:guntha|gunta)", "guntha"),
    (r"(?:cent(?:s)?)", "cent"),
    # Hindi/Marathi script units
    ("\u090f\u0915\u0921\u093c|\u090f\u0915\u095c|acre", "acre"),
    ("\u0939\u0947\u0915\u094d\u091f\u0947\u092f\u0930|\u0939\u0947\u0915\u094d\u091f\u0930|hectare|ha", "hectare"),
    ("\u092c\u0940\u0918\u093e|bigha", "bigha"),
    ("\u0917\u0941\u0902\u0920\u093e|guntha", "guntha"),
)


def _extract_area(normalized: str) -> str | None:
    """Extract affected crop area like '2 acre' / '1.5 hectare'."""
    num = r"(\d+(?:[\.,]\d+)?)"
    for pattern, unit in AREA_UNIT_PATTERNS:
        m = re.search(rf"\b{num}\s*{pattern}\b", normalized, flags=re.IGNORECASE)
        if m:
            value = m.group(1).replace(",", ".")
            if "." in value:
                value = value.rstrip("0").rstrip(".")
            return f"{value} {unit}"
        m = re.search(rf"(?:{pattern})\s*(\d+(?:[\.,]\d+)?)\b", normalized, flags=re.IGNORECASE)
        if m:
            value = m.group(1).replace(",", ".")
            if "." in value:
                value = value.rstrip("0").rstrip(".")
            return f"{value} {unit}"
    return None


def normalize_area(value: str) -> str | None:
    """Normalize a user-supplied area string."""
    text = " ".join((value or "").strip().lower().split())
    if not text:
        return None
    return _extract_area(text) or ((value or "").strip()[:32] or None)


def normalize_date(value: str) -> str | None:
    """Normalize a user-supplied date string to DD/MM/YYYY.

    Accepts the same flexible formats as message extraction, so manually
    corrected dates in the review card are stored consistently.
    """
    text = " ".join((value or "").lower().split())
    if not text:
        return None
    return _extract_date(text)


def _format_date(day: str, month: str, year: str) -> str | None:
    """Normalize date components to DD/MM/YYYY if valid."""
    try:
        dd, mm = int(day), int(month)
        yyyy = int(year)
        if yyyy < 100:
            yyyy += 2000
        parsed = datetime(yyyy, mm, dd).date()
        return parsed.strftime("%d/%m/%Y")
    except ValueError:
        logger.warning("Invalid date components day=%s month=%s year=%s", day, month, year)
        return None


def merge_extraction(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Merge newly extracted fields into existing claim fields, preferring non-empty new values."""
    merged = {
        "crop": incoming.get("crop") or existing.get("crop") or "",
        "damage": incoming.get("damage") or existing.get("damage") or "",
        "village": incoming.get("village") or existing.get("village") or "",
        "date": incoming.get("date") or existing.get("date") or "",
        "area": incoming.get("area") or existing.get("area") or "",
    }
    missing = [k for k in REQUIRED_FIELDS if not merged[k]]
    merged["missing"] = missing
    merged["confidence"] = round((len(REQUIRED_FIELDS) - len(missing)) / len(REQUIRED_FIELDS), 2)
    return merged
