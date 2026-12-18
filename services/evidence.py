"""Evidence capture and verification for KisanVaani (R2).

- Extracts EXIF GPS + capture timestamp from uploaded photos.
- Computes SHA-256 and perceptual average hash for duplicate-photo detection.
- Classifies crop-damage type from photo (OpenAI vision when configured, else heuristic).
- Checks weather for the claimed date/location via Open-Meteo.
- Detects likely duplicate claims.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from datetime import datetime
from io import BytesIO
from typing import Any

import requests
from PIL import ExifTags, Image, ImageFilter, ImageStat

from config import OPENAI_API_KEY

logger = logging.getLogger(__name__)
TIMEOUT = 15

DAMAGE_LABELS = {
    "rain": "rain", "flood": "rain", "waterlogging": "rain",
    "drought": "drought", "dry": "drought",
    "pest": "pest", "insect": "pest", "disease": "pest",
    "fire": "fire", "burn": "fire",
    "storm": "storm", "wind": "storm", "cyclone": "storm",
    "hail": "hail", "hailstorm": "hail",
}


def extract_exif_metadata(data: bytes) -> dict[str, Any]:
    """Extract GPS coordinates and capture timestamp from image EXIF."""
    out: dict[str, Any] = {"lat": None, "lon": None, "captured_at": None, "has_gps": False}
    try:
        with Image.open(BytesIO(data)) as img:
            exif = img._getexif() or {}
        if not exif:
            return out
        tagged = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
        out["captured_at"] = _parse_exif_dt(tagged.get("DateTimeOriginal") or tagged.get("DateTime"))
        gps_info = tagged.get("GPSInfo")
        if isinstance(gps_info, dict):
            gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_info.items()}
            lat = _to_deg(gps.get("GPSLatitude"))
            lon = _to_deg(gps.get("GPSLongitude"))
            if lat is not None and lon is not None:
                if str(gps.get("GPSLatitudeRef", "N")).upper() == "S":
                    lat = -lat
                if str(gps.get("GPSLongitudeRef", "E")).upper() == "W":
                    lon = -lon
                out["lat"], out["lon"], out["has_gps"] = round(lat, 6), round(lon, 6), True
    except Exception:
        logger.exception("EXIF extraction failed")
    return out


def _parse_exif_dt(value: Any) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y:%m:%d %H:%M:%S").isoformat(sep=" ", timespec="seconds")
    except Exception:
        return str(value)[:32]


def _to_deg(value: Any) -> float | None:
    try:
        if not value or len(value) != 3:
            return None
        def _f(x):
            return float(x[0]) / float(x[1]) if isinstance(x, tuple) else float(x)
        d, m, s = (_f(value[0]), _f(value[1]), _f(value[2]))
        return d + m / 60.0 + s / 3600.0
    except Exception:
        return None


def compute_hashes(data: bytes) -> dict[str, str]:
    """Return SHA-256 and perceptual average hash (ahash) for an image."""
    sha = hashlib.sha256(data).hexdigest()
    ahash = ""
    try:
        with Image.open(BytesIO(data)) as img:
            pixels = list(img.convert("L").resize((8, 8)).getdata())
        avg = sum(pixels) / len(pixels)
        bits = "".join("1" if p >= avg else "0" for p in pixels)
        ahash = f"{int(bits, 2):016x}"
    except Exception:
        logger.exception("ahash failed")
    return {"sha256": sha, "ahash": ahash}


def hamming_distance(a: str, b: str) -> int:
    if not a or not b or len(a) != len(b):
        return 64
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except Exception:
        return 64


def is_duplicate_photo(new_sha: str, new_ahash: str, existing: list[dict[str, str]]) -> tuple[bool, str]:
    """Detect exact or near-duplicate photo."""
    for item in existing:
        if new_sha and item.get("sha256") == new_sha:
            return True, "exact SHA-256 match with an existing claim photo"
        dist = hamming_distance(new_ahash, item.get("ahash", ""))
        if new_ahash and item.get("ahash") and dist <= 5:
            return True, f"near-duplicate image (ahash distance {dist})"
    return False, ""


def classify_damage_from_photo(data: bytes, filename: str = "photo.jpg") -> dict[str, Any]:
    """Classify damage type from photo. Uses OpenAI vision when available."""
    if OPENAI_API_KEY:
        result = _classify_openai(data, filename)
        if result.get("label") and result.get("label") != "unknown":
            return result
        # fall through to heuristic when model is unavailable/errors
        heuristic = _classify_heuristic(data)
        if result.get("reason"):
            heuristic["vision_note"] = result["reason"]
        return heuristic
    return _classify_heuristic(data)


def _classify_openai(data: bytes, filename: str) -> dict[str, Any]:
    try:
        b64 = base64.b64encode(data).decode("ascii")
        mime = "image/jpeg"
        lower = filename.lower()
        if lower.endswith(".png"):
            mime = "image/png"
        elif lower.endswith(".webp"):
            mime = "image/webp"
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": (
                        "You are an agriculture crop-damage assessor. Classify the crop damage in this photo. "
                        "Reply with ONLY JSON: {\"label\":\"rain|drought|pest|fire|storm|hail|unknown\","
                        "\"confidence\":0.0-1.0,\"reason\":\"short reason\"}. "
                        "Labels: rain includes flood/waterlogging; pest includes insect/disease; storm includes wind/cyclone."
                    )},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ]}],
                "max_tokens": 120,
                "temperature": 0,
            },
            timeout=30,
        )
        resp.raise_for_status()
        text = (((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            obj = json.loads(text[start:end + 1])
            label = DAMAGE_LABELS.get(str(obj.get("label", "")).lower().strip(), "unknown")
            conf = max(0.0, min(1.0, float(obj.get("confidence", 0) or 0)))
            return {"label": label, "confidence": round(conf, 2), "reason": str(obj.get("reason", ""))[:200], "method": "openai-vision"}
    except Exception:
        logger.exception("OpenAI damage classification failed")
    return {"label": "unknown", "confidence": 0.0, "reason": "vision classification unavailable", "method": "openai-vision"}


def _classify_heuristic(data: bytes) -> dict[str, Any]:
    """Simple color/texture heuristic fallback when no vision model is configured."""
    try:
        with Image.open(BytesIO(data)) as img:
            rgb = img.convert("RGB").resize((128, 128))
            hsv = img.convert("HSV").resize((128, 128))
            r, g, b = ImageStat.Stat(rgb).mean
            _h, s, v = ImageStat.Stat(hsv).mean
            edge_mean = ImageStat.Stat(img.convert("L").resize((128, 128)).filter(ImageFilter.FIND_EDGES)).mean[0]
        if r > 120 and g < 100 and b < 90 and s > 80:
            return {"label": "fire", "confidence": 0.62, "reason": "dominant red/burnt tones", "method": "heuristic"}
        if g < 90 and b < 90 and v < 110:
            return {"label": "drought", "confidence": 0.58, "reason": "brown/dry low-vegetation tones", "method": "heuristic"}
        if b > g and b > 100:
            return {"label": "rain", "confidence": 0.55, "reason": "cool/waterlogged tones", "method": "heuristic"}
        if g > r and g > b and edge_mean > 18:
            return {"label": "pest", "confidence": 0.55, "reason": "green foliage with irregular patchy texture", "method": "heuristic"}
        if v > 160 and s < 60:
            return {"label": "hail", "confidence": 0.52, "reason": "bright pale patches", "method": "heuristic"}
        if edge_mean > 25:
            return {"label": "storm", "confidence": 0.5, "reason": "high-contrast broken texture", "method": "heuristic"}
        return {"label": "unknown", "confidence": 0.35, "reason": "no strong visual signal; manual review needed", "method": "heuristic"}
    except Exception:
        logger.exception("Heuristic classification failed")
        return {"label": "unknown", "confidence": 0.0, "reason": "classification failed", "method": "heuristic"}


def geocode_location(name: str) -> dict[str, Any] | None:
    """Resolve a village/place name to coordinates via Open-Meteo geocoding."""
    if not name:
        return None
    try:
        resp = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": name, "count": 1, "language": "en", "format": "json"},
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
        results = (resp.json() or {}).get("results") or []
        if not results:
            return None
        r = results[0]
        return {"lat": r.get("latitude"), "lon": r.get("longitude"), "name": r.get("name"), "country": r.get("country"), "admin1": r.get("admin1")}
    except Exception:
        logger.exception("Geocoding failed for %s", name)
        return None


def check_weather_for_date(lat: float, lon: float, date_yyyy_mm_dd: str) -> dict[str, Any]:
    """Check weather on the claimed date using Open-Meteo archive API."""
    try:
        resp = requests.get(
            "https://archive-api.open-meteo.com/v1/archive",
            params={
                "latitude": lat, "longitude": lon,
                "start_date": date_yyyy_mm_dd, "end_date": date_yyyy_mm_dd,
                "daily": "precipitation_sum,rain_sum,wind_speed_10m_max,temperature_2m_max,temperature_2m_min",
                "timezone": "auto",
            },
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
        daily = (resp.json() or {}).get("daily") or {}

        def _first(key):
            values = daily.get(key) or []
            return values[0] if values else None

        precip = _first("precipitation_sum")
        rain = _first("rain_sum")
        wind = _first("wind_speed_10m_max")
        tmax = _first("temperature_2m_max")
        tmin = _first("temperature_2m_min")
        signals = []
        if (precip or 0) > 10:
            signals.append("heavy_rain")
        elif (precip or 0) > 2:
            signals.append("rain")
        if (wind or 0) > 40:
            signals.append("high_wind")
        if (tmax or 0) >= 40:
            signals.append("heat")
        return {
            "ok": True, "date": date_yyyy_mm_dd, "lat": lat, "lon": lon,
            "precipitation_sum_mm": precip, "rain_sum_mm": rain,
            "wind_speed_10m_max_kmh": wind, "temp_max_c": tmax, "temp_min_c": tmin,
            "signals": signals,
            "summary": f"precip={precip}mm rain={rain}mm wind_max={wind}km/h tmax={tmax}C tmin={tmin}C",
            "source": "open-meteo-archive",
        }
    except Exception as exc:
        logger.exception("Weather check failed lat=%s lon=%s date=%s", lat, lon, date_yyyy_mm_dd)
        return {"ok": False, "date": date_yyyy_mm_dd, "lat": lat, "lon": lon, "error": str(exc)[:200], "source": "open-meteo-archive"}


def normalize_claim_date_for_api(date_str: str | None) -> str | None:
    """Convert DD/MM/YYYY to YYYY-MM-DD for weather APIs."""
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str.strip(), "%d/%m/%Y").strftime("%Y-%m-%d")
    except Exception:
        return None


def build_verification_summary(photos: list[dict[str, Any]], weather: dict[str, Any] | None, duplicate_claims: list[str]) -> dict[str, Any]:
    """Build a compact verification summary for UI/PDF."""
    geo_photos = [p for p in photos if p.get("has_gps")]
    ts_photos = [p for p in photos if p.get("captured_at")]
    damage_labels = [p.get("damage_label") for p in photos if p.get("damage_label") and p.get("damage_label") != "unknown"]
    return {
        "photo_count": len(photos),
        "geo_tagged_count": len(geo_photos),
        "timestamped_count": len(ts_photos),
        "has_min_3_photos": len(photos) >= 3,
        "all_photos_geo_tagged": len(photos) > 0 and len(geo_photos) == len(photos),
        "all_photos_timestamped": len(photos) > 0 and len(ts_photos) == len(photos),
        "damage_labels": damage_labels,
        "weather_checked": bool(weather and weather.get("ok")),
        "weather_signal": ", ".join((weather or {}).get("signals") or []) or "none",
        "duplicate_claims": duplicate_claims,
        "duplicate_claim_detected": len(duplicate_claims) > 0,
    }
